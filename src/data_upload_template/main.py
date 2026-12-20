import uvicorn

from .app import app, configure_logging
from .config import get_settings


def main() -> None:
    settings = get_settings()
    configure_logging()
    uvicorn.run(app, host=settings.host, port=settings.port, log_config=None)


if __name__ == "__main__":
    main()
