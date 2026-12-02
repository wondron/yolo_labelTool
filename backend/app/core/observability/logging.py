from __future__ import annotations

import logging
from logging.handlers import TimedRotatingFileHandler

from app.core.config.settings import LoggingSettings

_FORMAT = "%(asctime)s | %(levelname)-7s | %(name)-12s | %(message)s"


def setup_logger(settings: LoggingSettings) -> None:
    """Console plus a daily log file (15 days kept); uvicorn's own loggers use the same handlers."""
    formatter = logging.Formatter(_FORMAT, datefmt="%m-%d %H:%M:%S")
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    if settings.save_to_file:
        settings.log_dir.mkdir(parents=True, exist_ok=True)
        file_handler = TimedRotatingFileHandler(
            settings.log_dir / "app.log", when="midnight", backupCount=15, encoding="utf-8"
        )
        file_handler.suffix = "%Y-%m-%d"
        handlers.append(file_handler)

    root = logging.getLogger()
    root.setLevel(logging.INFO)
    for old in root.handlers[:]:
        root.removeHandler(old)
        old.close()
    for handler in handlers:
        handler.setFormatter(formatter)
        root.addHandler(handler)

    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        uvicorn_logger = logging.getLogger(name)
        uvicorn_logger.handlers.clear()
        uvicorn_logger.propagate = True
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
