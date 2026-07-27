import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

from ruccourse.logging_utils import LOG_BACKUP_COUNT, MAX_LOG_BYTES, configure_logging


def test_log_file_handler_rotates(tmp_path: Path) -> None:
    """Without rotation a selection week leaves tens of MB behind per semester."""
    log_file = tmp_path / "logs" / "ruccourse.log"
    configure_logging(log_file)
    try:
        handlers = [
            handler
            for handler in logging.getLogger().handlers
            if isinstance(handler, RotatingFileHandler)
        ]
        assert len(handlers) == 1
        handler = handlers[0]
        assert handler.maxBytes == MAX_LOG_BYTES
        assert handler.backupCount == LOG_BACKUP_COUNT
        logging.getLogger("ruccourse").info("hello")
        handler.flush()
        assert "hello" in log_file.read_text(encoding="utf-8")
    finally:
        logging.getLogger().handlers.clear()


def test_transport_logging_is_quiet_unless_debugging(tmp_path: Path) -> None:
    """One httpx line per request crowds out everything that explains a run."""
    log_file = tmp_path / "logs" / "ruccourse.log"
    try:
        configure_logging(log_file)
        assert logging.getLogger("httpx").level == logging.WARNING
        configure_logging(log_file, debug=True)
        assert logging.getLogger("httpx").getEffectiveLevel() == logging.DEBUG
    finally:
        logging.getLogger().handlers.clear()
        logging.getLogger("httpx").setLevel(logging.NOTSET)
        logging.getLogger("httpcore").setLevel(logging.NOTSET)
