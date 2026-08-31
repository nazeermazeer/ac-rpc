"""Compressor log reading and parsing."""

from __future__ import annotations

import html
import os
import random
import re
import time
from pathlib import Path
from urllib.parse import unquote, urlparse

from config import COCOA_EPOCH_OFFSET, COMPRESSOR_LOG_FILES, LOGGER, VERBS
from models import CompressorLogActivity

LOG_TMS_RE = re.compile(r'\btms="(?P<tms>\d+(?:\.\d+)?)"')
LOG_MSG_RE = re.compile(r'\bmsg="(?P<msg>.*?)"')
LOG_TARGET_RE = re.compile(r"job target: (?P<target>\S+)")
LOG_DONE_RE = re.compile(r"Time for .*? transcode (?P<seconds>\d+(?:\.\d+)?) seconds\.Done _processRequest")


def read_recent_text(path: Path, max_bytes: int = 256_000) -> str:
    try:
        with path.open("rb") as file:
            file.seek(0, os.SEEK_END)
            size = file.tell()
            file.seek(max(size - max_bytes, 0))
            return file.read().decode("utf-8", errors="replace")
    except OSError:
        return ""


def do_variation() -> str:
    return random.choice(VERBS)


def compressor_log_activity() -> CompressorLogActivity | None:
    newest: CompressorLogActivity | None = None
    for path in COMPRESSOR_LOG_FILES:
        activity = compressor_log_activity_from_text(read_recent_text(path))
        if activity:
            LOGGER.debug("Active Compressor log entry in %s: %s", path.name, activity.target)
        if activity and (newest is None or activity.started_at > newest.started_at):
            newest = activity
    return newest


def compressor_log_activity_from_text(text: str) -> CompressorLogActivity | None:
    active_start_tms: float | None = None
    active_target = ""
    active_status = do_variation()
    for line in text.splitlines():
        tms = log_timestamp(line)
        if tms is None:
            continue
        message = log_message(line)
        if not message:
            continue
        if "starting _processRequest for job target:" in message:
            active_start_tms = tms
            active_target = target_name_from_log_message(message)
            active_status = do_variation()
            continue
        if active_start_tms is None or tms < active_start_tms:
            continue
        if LOG_DONE_RE.search(message):
            active_start_tms = None
            active_target = ""
            active_status = do_variation()
        elif "Cancelling." in message or "Processing service request end." in message:
            active_start_tms = None
            active_target = ""
            active_status = "Crucifying"
    if active_start_tms is None:
        return None
    started_at = int(active_start_tms + COCOA_EPOCH_OFFSET)
    elapsed_seconds = max(int(time.time()) - started_at, 0)
    return CompressorLogActivity(active_target, started_at, elapsed_seconds, active_status)


def log_timestamp(line: str) -> float | None:
    match = LOG_TMS_RE.search(line)
    if not match:
        return None
    try:
        return float(match.group("tms"))
    except ValueError:
        return None


def log_message(line: str) -> str:
    match = LOG_MSG_RE.search(line)
    return html.unescape(match.group("msg")) if match else ""


def target_name_from_log_message(message: str) -> str:
    match = LOG_TARGET_RE.search(message)
    if not match:
        return ""
    target = match.group("target")
    parsed = urlparse(target)
    path = unquote(parsed.path if parsed.scheme else target)
    return Path(path).name[:64]

