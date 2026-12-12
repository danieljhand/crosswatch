"""Application logging.

Writes a rotating log file under the app data directory (CROSSWATCH_HOME or
~/.local/share/crosswatch). The TUI itself never writes to stdout/stderr for
diagnostics — that would corrupt the terminal — so everything diagnostic goes
to this file. Console logging is opt-in via CROSSWATCH_LOG=debug.
"""

from __future__ import annotations

import logging
import os
from logging.handlers import RotatingFileHandler
from pathlib import Path

LOGGER_NAME = "crosswatch"
_configured = False


def _app_log_dir() -> Path:
    base = os.environ.get("CROSSWATCH_HOME")
    if base:
        return Path(base)
    return Path.home() / ".local" / "share" / "crosswatch"


def get_logger() -> logging.Logger:
    """Return the configured application logger (idempotent)."""
    global _configured
    logger = logging.getLogger(LOGGER_NAME)
    if _configured:
        return logger

    logger.setLevel(logging.DEBUG)
    logger.propagate = False
    try:
        log_dir = _app_log_dir()
        log_dir.mkdir(parents=True, exist_ok=True)
        handler: logging.Handler = RotatingFileHandler(
            log_dir / "crosswatch.log", maxBytes=512_000, backupCount=2,
            encoding="utf-8",
        )
        handler.setFormatter(logging.Formatter(
            "%(asctime)s %(levelname)-8s %(name)s: %(message)s"))
        logger.addHandler(handler)
    except OSError:
        # unwritable data dir: fall back to last-resort stderr handler
        logger.addHandler(logging.StreamHandler())

    if os.environ.get("CROSSWATCH_LOG", "").lower() in ("debug", "1", "true"):
        console = logging.StreamHandler()
        console.setFormatter(logging.Formatter("%(levelname)-8s %(message)s"))
        logger.addHandler(console)
        logger.setLevel(logging.DEBUG)

    _configured = True
    return logger


log = get_logger()
