import logging
import sys
import time
import uuid
from collections.abc import Awaitable, Callable
from importlib.metadata import version

import structlog
from fastapi import FastAPI, Request, Response, status
from starlette.middleware.base import BaseHTTPMiddleware

REQUEST_ID_HEADER = "x-request-id"
SERVICE = "data-upload-template"

_PROBE_PATHS = frozenset({"/health/checks", "/startup/checks", "/readiness/checks"})


def _add_service(
    _: structlog.types.WrappedLogger, __: str, event_dict: structlog.types.EventDict
) -> structlog.types.EventDict:
    """Adds the service's name and version, to tell deployments apart."""
    event_dict.setdefault("service", SERVICE)
    event_dict.setdefault("version", _VERSION)
    return event_dict


_VERSION = version(SERVICE)

# Processors shared by structlog loggers and stdlib loggers (uvicorn, libraries).
_shared_processors: list[structlog.types.Processor] = [
    structlog.contextvars.merge_contextvars,
    _add_service,
    structlog.stdlib.add_logger_name,
    structlog.stdlib.add_log_level,
    structlog.stdlib.ExtraAdder(),
    structlog.processors.TimeStamper(fmt="iso", utc=True),
    structlog.processors.StackInfoRenderer(),
]


def configure_logging(level: int | str = logging.INFO, json_logs: bool = True) -> None:
    """Routes all logging, structlog's and the standard library's, to stdout.

    Both go through the same processors, so uvicorn's and libraries' records
    carry the same fields (timestamp, level, logger name, the request's bound
    context) as the application's. Uvicorn's own handlers are removed so its
    records are not printed twice, and its access log is turned off, since
    :func:`add_request_logging` logs every request instead. Uvicorn's
    "Exception in ASGI application" record is dropped too: the application's
    exception handler already logs that traceback.

    Call it once at startup, before anything logs, and start uvicorn with
    ``log_config=None`` so it keeps this setup. Calling it again replaces the
    root logger's handlers.

    Args:
        level: The lowest level to emit, as a number or a name such as
            ``"DEBUG"``.
        json_logs: Whether to write one JSON object per line, for log
            collectors. Otherwise logs are colored and readable, for local
            development, and tracebacks are printed as usual.
    """
    structlog.configure(
        processors=[
            *_shared_processors,
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )

    renderer: structlog.types.Processor = (
        structlog.processors.JSONRenderer()
        if json_logs
        else structlog.dev.ConsoleRenderer()
    )
    formatter = structlog.stdlib.ProcessorFormatter(
        foreign_pre_chain=_shared_processors,
        processors=[
            structlog.stdlib.ProcessorFormatter.remove_processors_meta,
            # Structured tracebacks, without frame locals (noisy, may hold secrets).
            *(
                [
                    structlog.processors.ExceptionRenderer(
                        structlog.tracebacks.ExceptionDictTransformer(show_locals=False)
                    )
                ]
                if json_logs
                else []
            ),
            renderer,
        ],
    )

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(formatter)
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level)

    for name in ("uvicorn", "uvicorn.error"):
        logger = logging.getLogger(name)
        logger.handlers = []
        logger.propagate = True
    uvicorn_error = logging.getLogger("uvicorn.error")
    uvicorn_error.filters = [
        f for f in uvicorn_error.filters if f is not _drop_asgi_exception
    ]
    uvicorn_error.addFilter(_drop_asgi_exception)
    logging.getLogger("uvicorn.access").disabled = True


def _drop_asgi_exception(record: logging.LogRecord) -> bool:
    """Drops uvicorn's record of an exception that escaped the application.

    Starlette re-raises an unhandled exception after the application's handler
    has logged it and sent the 500 response, so uvicorn would log the same
    traceback a second time.

    Returns:
        Whether to keep the record.
    """
    return not str(record.msg).startswith("Exception in ASGI application")


def current_request_id() -> str | None:
    """Returns the id of the request being handled.

    Returns:
        The id :func:`add_request_logging` bound for this request, or ``None``
        outside a request.
    """
    return structlog.contextvars.get_contextvars().get("request_id")


def add_request_logging(app: FastAPI) -> None:
    """Adds a middleware that logs every request once, when it finishes.

    Each request gets an id: the client's ``x-request-id`` header if it sent
    one, otherwise a new one. The id, method and path are bound to the logging
    context, so every record logged while handling the request carries them,
    and the id is returned in the response's ``x-request-id`` header.

    The record also names the matched route, such as
    ``/projects/{project_id}/files``, to group requests by endpoint, and the
    signed-in user, if any. Health probes are logged at debug level only.

    Args:
        app: The application to add the middleware to.
    """
    app.add_middleware(BaseHTTPMiddleware, dispatch=_log_requests)


_request_logger = structlog.stdlib.get_logger("app.request")


async def _log_requests(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """Binds the request's context, then logs its outcome and duration.

    Every request gets exactly one ``request completed`` record, a crash
    included. An exception that gets this far was handled by no one inside, so
    it becomes a 500: it is logged as one and raised on. Its traceback is logged
    once, at error level, by the handler for unexpected errors, which runs
    outside this middleware.

    Raises:
        Exception: Whatever the endpoint raised and no handler inside caught.
    """
    request_id = request.headers.get(REQUEST_ID_HEADER) or uuid.uuid4().hex
    structlog.contextvars.clear_contextvars()
    structlog.contextvars.bind_contextvars(
        request_id=request_id, method=request.method, path=request.url.path
    )
    start = time.perf_counter()
    try:
        response = await call_next(request)
    except Exception:
        _log_completed(request, status.HTTP_500_INTERNAL_SERVER_ERROR, start)
        raise
    response.headers[REQUEST_ID_HEADER] = request_id
    _log_completed(request, response.status_code, start)
    return response


def _log_completed(request: Request, status_code: int, start: float) -> None:
    """Writes the request's one ``request completed`` record."""
    level = logging.DEBUG if request.url.path in _PROBE_PATHS else logging.INFO
    _request_logger.log(
        level,
        "request completed",
        status_code=status_code,
        duration_ms=_elapsed_ms(start),
        **request_fields(request),
    )


def request_fields(request: Request) -> dict[str, str]:
    """Returns what the endpoint learned about a request: its route and user.

    Only those that are known are included, so a record without a ``user_id``
    is one with no signed-in user, not one with an empty value.

    The endpoint runs in a copy of the logging context, so values it binds there
    do not reach this middleware; the user's id travels on ``request.state``.
    """
    fields: dict[str, str] = {}
    if (route := getattr(request.scope.get("route"), "path", None)) is not None:
        fields["route"] = route
    if (user_id := getattr(request.state, "user_id", None)) is not None:
        fields["user_id"] = str(user_id)
    return fields


def _elapsed_ms(start: float) -> float:
    """Returns the milliseconds since ``start``, a ``time.perf_counter()`` value."""
    return round((time.perf_counter() - start) * 1000, 2)
