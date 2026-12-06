import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

from rucourse.logging_utils import LOG_BACKUP_COUNT, MAX_LOG_BYTES, configure_logging


def test_log_file_handler_rotates(tmp_path: Path) -> None:
    """Without rotation a selection week leaves tens of MB behind per semester."""
    log_file = tmp_path / "logs" / "rucourse.log"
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
        logging.getLogger("rucourse").info("hello")
        handler.flush()
        assert "hello" in log_file.read_text(encoding="utf-8")
    finally:
        logging.getLogger().handlers.clear()


def test_transport_logging_is_quiet_unless_debugging(tmp_path: Path) -> None:
    """One httpx2 line per request crowds out everything that explains a run."""
    log_file = tmp_path / "logs" / "rucourse.log"
    try:
        configure_logging(log_file)
        assert logging.getLogger("httpcore2").level == logging.WARNING
        configure_logging(log_file, debug=True)
        assert logging.getLogger("httpcore2").getEffectiveLevel() == logging.DEBUG
        assert logging.getLogger("httpx2").level == logging.WARNING
    finally:
        logging.getLogger().handlers.clear()
        logging.getLogger("httpx2").setLevel(logging.NOTSET)
        logging.getLogger("httpcore2").setLevel(logging.NOTSET)


def test_brackets_in_a_log_line_are_printed_as_they_are(tmp_path: Path) -> None:
    """Course names and raw replies are outside text, not Rich markup."""
    from io import StringIO

    from rich.console import Console

    out = StringIO()
    try:
        configure_logging(
            tmp_path / "rucourse.log", console=Console(file=out, width=200)
        )
        logging.getLogger("rucourse").warning("数学[b]分析 回复 [/x]")
        assert "数学[b]分析 回复 [/x]" in out.getvalue()
    finally:
        logging.getLogger().handlers.clear()
