"""Application constants and logging configuration."""

from __future__ import annotations

import logging
import os
from pathlib import Path

OP_HANDSHAKE = 0
OP_FRAME = 1
OP_CLOSE = 2
ACTIVITY_WATCHING = 3
SUCCESS = logging.INFO + 5
logging.addLevelName(SUCCESS, "SUCCESS")
LOGGER = logging.getLogger("ac_rpc")

VERBS = [
    "Rendering", "Processing", "Encoding", "Transcoding", "Generating",
    "Digitizing", "Producing", "Building", "Making", "Designing",
    "Concieving", "Force-pushing", "Erecting", "Publishing", "Crafting",
    "Birthing", "Yoinking", "Crucifying", "Flipping Off", "Whipping",
    "Beating", "Slapping", "Punching", "Fighting", "Kicking", "Nitpicking",
    "Shooting", "Constructing", "Assembling", "Manufacturing", "Fabricating",
    "Inagurating", "Imagining", "Cooking Up", "Concocting", "Initiating",
    "Devising", "Demolishing", "Tearing Down", "Pushing", "Dismembering",
    "Flattening", "Blowing Up", "Brewing", "Cracking", "Shitting Out",
    "Pooping", "Castrating", "Creaming", "Jerking",
]

KNOWN_APPS = {"Compressor": {"details": "Rendering in Compressor"}}
DEFAULT_IDLE_DETAILS = "Waiting for Compressor"
COCOA_EPOCH_OFFSET = 978307200
COMPRESSOR_LOG_DIR = Path.home() / "Library" / "Logs" / "Compressor"
COMPRESSOR_LOG_FILES = (
    COMPRESSOR_LOG_DIR / "servicecontroller:com.apple.stomp.transcoder.stomp.log",
    COMPRESSOR_LOG_DIR / "requestprocessor:com.apple.compressor.contentcontroller.log",
    COMPRESSOR_LOG_DIR / "jobcontroller:com.apple.compressor.cluster.admin.log",
)


class ColorFormatter(logging.Formatter):
    COLORS = {
        logging.DEBUG: "\033[36m",
        logging.INFO: "\033[34m",
        SUCCESS: "\033[32m",
        logging.WARNING: "\033[33m",
        logging.ERROR: "\033[31m",
        logging.CRITICAL: "\033[1;31m",
    }
    RESET = "\033[0m"

    def format(self, record: logging.LogRecord) -> str:
        message = super().format(record)
        color = self.COLORS.get(record.levelno)
        return f"{color}{message}{self.RESET}" if color else message


def log_success(self: logging.Logger, message: str, *args: object, **kwargs: object) -> None:
    if self.isEnabledFor(SUCCESS):
        self._log(SUCCESS, message, args, **kwargs)


logging.Logger.success = log_success  # type: ignore[attr-defined]


def configure_logging(verbose: bool, log_file: Path | None) -> None:
    level = logging.DEBUG if verbose else logging.INFO
    formatter = logging.Formatter("%(asctime)s %(levelname)s %(message)s")
    console_formatter = ColorFormatter("%(asctime)s %(levelname)s %(message)s")

    LOGGER.handlers.clear()
    LOGGER.setLevel(level)
    LOGGER.propagate = False

    console_handler = logging.StreamHandler()
    console_handler.setLevel(level)
    console_handler.setFormatter(console_formatter)
    LOGGER.addHandler(console_handler)

    if log_file is not None:
        file_handler = logging.FileHandler(log_file, encoding="utf-8")
        file_handler.setLevel(level)
        file_handler.setFormatter(formatter)
        LOGGER.addHandler(file_handler)
