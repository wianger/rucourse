from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

from rich.console import Console
from rich.logging import RichHandler

MAX_LOG_BYTES = 5 * 1024 * 1024
LOG_BACKUP_COUNT = 3


def configure_logging(
    log_file: Path,
    *,
    verbose: bool = False,
    debug: bool = False,
    console: Console | None = None,
) -> None:
    log_file.parent.mkdir(parents=True, exist_ok=True)
    level = logging.DEBUG if debug else logging.INFO
    console_level = logging.WARNING
    if verbose:
        console_level = logging.INFO
    if debug:
        console_level = logging.DEBUG
    root = logging.getLogger()
    root.setLevel(level)
    root.handlers.clear()
    # Sharing the Console with the live dashboard lets Rich redraw around
    # log lines instead of tearing the table.
    handler = RichHandler(console=console, rich_tracebacks=debug, markup=True)
    handler.setLevel(console_level)
    # Rotate: a selection week at a few req/s writes tens of MB, and the file
    # otherwise survives across semesters.
    file_handler = RotatingFileHandler(
        log_file,
        maxBytes=MAX_LOG_BYTES,
        backupCount=LOG_BACKUP_COUNT,
        encoding="utf-8",
    )
    file_handler.setLevel(level)
    formatter = logging.Formatter(
        "%(asctime)s - %(levelname)s - %(name)s - %(message)s"
    )
    file_handler.setFormatter(formatter)
    root.addHandler(handler)
    root.addHandler(file_handler)
    # One httpx line per request is most of a long run's log, and it quotes the
    # URL, which for a notification holds the key: never, then, even with
    # --debug. httpcore has the connections without the URLs.
    # Set either way: configure_logging can run twice in one process.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.NOTSET if debug else logging.WARNING)
