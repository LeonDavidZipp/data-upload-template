import logging
import sys
import time
import uuid
from collections.abc import Awaitable, Callable

import structlog
from fastapi import FastAPI, Request, Response
from starlette.middleware.base import BaseHTTPMiddleware

REQUEST_ID_HEADER = "x-request-id"

# Processors shared by structlog loggers and stdlib loggers (uvicorn, libraries).
_shared_processors: list[structlog.types.Processor] = [
    structlog.contextvars.merge_contextvars,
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

    Args:
        app: The application to add the middleware to.
    """
    app.add_middleware(BaseHTTPMiddleware, dispatch=_log_requests)


_request_logger = structlog.stdlib.get_logger("app.request")


async def _log_requests(
    request: Request, call_next: Callable[[Request], Awaitable[Response]]
) -> Response:
    """Binds the request's context, then logs its outcome and duration.

    Raises:
        Exception: Whatever the endpoint raised, after logging it as failed.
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
        _request_logger.error("request failed", duration_ms=_elapsed_ms(start))
        raise
    response.headers[REQUEST_ID_HEADER] = request_id
    _request_logger.info(
        "request completed",
        status_code=response.status_code,
        duration_ms=_elapsed_ms(start),
    )
    return response


def _elapsed_ms(start: float) -> float:
    """Returns the milliseconds since ``start``, a ``time.perf_counter()`` value."""
    return round((time.perf_counter() - start) * 1000, 2)
