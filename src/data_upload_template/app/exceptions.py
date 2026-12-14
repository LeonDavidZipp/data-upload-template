from fastapi import FastAPI, Request, status
from fastapi.responses import JSONResponse


def generic_exception_handler(request: Request, exception: Exception) -> JSONResponse:
    return JSONResponse(
        content={"error_code": str(type(exception))},
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
    )


def add_exception_handlers(app: FastAPI):
    app.add_exception_handler(Exception, generic_exception_handler)
