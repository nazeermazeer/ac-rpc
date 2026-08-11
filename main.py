#!/usr/bin/env python3
"""
Publish Apple Compressor render activity to Discord Rich Presence.

Setup:
  1. Create a Discord application at https://discord.com/developers/applications
  2. Copy its Application ID.
  3. Start Discord.
  4. Run:
       DISCORD_CLIENT_ID=your_application_id python3 main.py

The script uses only the Python standard library. It talks to Discord through the
local IPC socket, Compressor logs, and AppleScript to detect Compressor.
"""

from __future__ import annotations

import argparse
import html
import json
import logging
import os
import random
import re
import socket
import struct
import subprocess
import sys
import time
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from urllib.parse import unquote, urlparse


OP_HANDSHAKE = 0
OP_FRAME = 1
OP_CLOSE = 2
ACTIVITY_WATCHING = 3
SUCCESS = logging.INFO + 5
logging.addLevelName(SUCCESS, "SUCCESS")
LOGGER = logging.getLogger("ac_rpc")


def log_success(self: logging.Logger, message: str, *args: object, **kwargs: object) -> None:
    if self.isEnabledFor(SUCCESS):
        self._log(SUCCESS, message, args, **kwargs)


logging.Logger.success = log_success  # type: ignore[attr-defined]

VERBS = ["Rendering", "Processing", "Encoding", "Transcoding", "Generating", "Digitizing", 
         "Producing", "Building", "Making", "Designing", "Concieving", "Force-pushing",
         "Erecting", "Publishing", "Crafting", "Birthing", "Yoinking", "Crucifying", 
         "Flipping Off", "Whipping", "Beating", "Slapping", "Punching", "Fighting",
         "Kicking", "Nitpicking", "Shooting", "Constructing", "Assembling", 
         "Manufacturing", "Fabricating", "Inagurating", "Imagining", "Cooking Up",
         "Concocting", "Initiating", "Devising", "Demolishing", "Tearing Down", 
         "Pushing", "Dismembering", "Flattening", "Blowing Up", "Brewing", "Cracking"]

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
        if not color:
            return message
        return f"{color}{message}{self.RESET}"


KNOWN_APPS = {
    "Compressor": {
        "details": "Rendering in Compressor",
    },
}

DEFAULT_IDLE_DETAILS = "Waiting for Compressor"
COCOA_EPOCH_OFFSET = 978307200
COMPRESSOR_LOG_DIR = Path.home() / "Library" / "Logs" / "Compressor"
COMPRESSOR_LOG_FILES = (
    COMPRESSOR_LOG_DIR / "servicecontroller:com.apple.stomp.transcoder.stomp.log",
    COMPRESSOR_LOG_DIR / "requestprocessor:com.apple.compressor.contentcontroller.log",
    COMPRESSOR_LOG_DIR / "jobcontroller:com.apple.compressor.cluster.admin.log",
)
TIMECODE_RE = re.compile(r"\b\d{1,2}:\d{2}(?::\d{2}(?:[;:.]\d{1,2})?)?\b")
TIME_AMOUNT_RE = re.compile(
    r"(?:(?P<hours>\d+)\s*(?:hours|hour|hrs|hr|h))?\s*"
    r"(?:(?P<minutes>\d+)\s*(?:minutes|minute|mins|min|m))?\s*"
    r"(?:(?P<seconds>\d+)\s*(?:seconds|second|secs|sec|s))?",
    re.IGNORECASE,
)
LOG_TMS_RE = re.compile(r'\btms="(?P<tms>\d+(?:\.\d+)?)"')
LOG_MSG_RE = re.compile(r'\bmsg="(?P<msg>.*?)"')
LOG_TARGET_RE = re.compile(r"job target: (?P<target>\S+)")
LOG_DONE_RE = re.compile(r"Time for .*? transcode (?P<seconds>\d+(?:\.\d+)?) seconds\.Done _processRequest")
PERCENT_RE = re.compile(r"\b(?P<percent>100(?:\.0+)?|\d{1,2}(?:\.\d+)?)\s*(?:%|percent\b)", re.IGNORECASE)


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




@dataclass(frozen=True)
class EditingActivity:
    app_name: str
    window_title: str
    started_at: int
    project: str = ""
    elapsed_seconds: int | None = None
    progress_percent: int | None = None
    status: str = "Rendering"

    @property
    def signature(self) -> tuple[str, str, int | None, int | None, str]:
        return (
            self.app_name,
            self.window_title,
            self.elapsed_seconds,
            self.progress_percent,
            self.status,
        )


class DiscordIpcError(RuntimeError):
    pass


@dataclass(frozen=True)
class CompressorLogActivity:
    target: str
    started_at: int
    elapsed_seconds: int
    progress_percent: int | None = None
    status: str = "Rendering"


class DiscordRichPresence:
    def __init__(self, client_id: str) -> None:
        self.client_id = client_id
        self.sock: socket.socket | None = None

    def connect(self) -> None:
        self.close()

        last_error: Exception | None = None
        for path in discord_ipc_paths():
            try:
                LOGGER.debug("Trying Discord IPC socket: %s", path)
                sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                sock.settimeout(5)
                sock.connect(str(path))
                self.sock = sock
                self._send(OP_HANDSHAKE, {"v": 1, "client_id": self.client_id})
                self._read()
                LOGGER.success("Connected to Discord IPC")
                return
            except OSError as exc:
                last_error = exc
                LOGGER.debug("Discord IPC socket unavailable: %s", exc)
                self.close()

        raise DiscordIpcError(
            "Could not connect to Discord. Make sure the Discord desktop app is running."
        ) from last_error

    def set_activity(self, activity: dict[str, Any] | None) -> None:
        self._send(
            OP_FRAME,
            {
                "cmd": "SET_ACTIVITY",
                "args": {"pid": os.getpid(), "activity": activity},
                "nonce": str(uuid.uuid4()),
            },
        )
        self._read()
        LOGGER.debug("Discord activity update accepted")

    def close(self) -> None:
        if self.sock is not None:
            try:
                self.sock.close()
                LOGGER.debug("Closed Discord IPC connection")
            finally:
                self.sock = None

    def _send(self, op: int, payload: dict[str, Any]) -> None:
        if self.sock is None:
            raise DiscordIpcError("Discord IPC is not connected.")

        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        self.sock.sendall(struct.pack("<II", op, len(body)) + body)

    def _read(self) -> dict[str, Any]:
        if self.sock is None:
            raise DiscordIpcError("Discord IPC is not connected.")

        header = self._recv_exact(8)
        op, length = struct.unpack("<II", header)
        body = self._recv_exact(length)

        if op == OP_CLOSE:
            raise DiscordIpcError("Discord closed the IPC connection.")

        try:
            return json.loads(body.decode("utf-8"))
        except json.JSONDecodeError as exc:
            raise DiscordIpcError("Discord returned an invalid IPC response.") from exc

    def _recv_exact(self, size: int) -> bytes:
        if self.sock is None:
            raise DiscordIpcError("Discord IPC is not connected.")

        chunks = bytearray()
        while len(chunks) < size:
            chunk = self.sock.recv(size - len(chunks))
            if not chunk:
                raise DiscordIpcError("Discord IPC connection closed.")
            chunks.extend(chunk)
        return bytes(chunks)


def discord_ipc_paths() -> list[Path]:
    roots = [
        os.environ.get("XDG_RUNTIME_DIR"),
        os.environ.get("TMPDIR"),
        "/tmp",
        "/var/tmp",
    ]

    paths: list[Path] = []
    for root in roots:
        if not root:
            continue
        root_path = Path(root)
        paths.extend(root_path / f"discord-ipc-{index}" for index in range(10))
    return paths


def frontmost_app() -> tuple[str, str]:
    script = """
tell application "System Events"
    set appName to name of first application process whose frontmost is true
    set windowName to ""
    try
        tell application process appName
            set windowName to name of front window
        end tell
    end try
    return appName & linefeed & windowName
end tell
"""
    try:
        completed = subprocess.run(
            ["osascript", "-e", script],
            check=False,
            capture_output=True,
            text=True,
            timeout=5,
        )
    except subprocess.TimeoutExpired:
        LOGGER.warning("Timed out while reading the frontmost app")
        raise RuntimeError("Timed out while reading the frontmost app.")

    if completed.returncode != 0:
        message = completed.stderr.strip() or "AppleScript failed."
        LOGGER.warning("Unable to read frontmost app: %s", message)
        raise RuntimeError(message)

    lines = completed.stdout.splitlines()
    app_name = lines[0].strip() if lines else ""
    window_title = lines[1].strip() if len(lines) > 1 else ""
    return app_name, window_title


def app_window_title(app_name: str) -> str:
    script = """
on run argv
    set appName to item 1 of argv
    tell application "System Events"
        set windowName to ""
        try
            tell application process appName
                set windowName to name of front window
            end tell
        end try
        return windowName
    end tell
end run
"""
    try:
        completed = subprocess.run(
            ["osascript", "-e", script, app_name],
            check=False,
            capture_output=True,
            text=True,
            timeout=5,
        )
    except subprocess.TimeoutExpired:
        return ""

    if completed.returncode != 0:
        return ""

    return completed.stdout.strip()


def app_accessibility_text(app_name: str, deep: bool = False) -> list[str]:
    if deep:
        script = """
on run argv
    set appName to item 1 of argv
    set foundText to {}
    tell application "System Events"
        try
            tell application process appName
                repeat with appWindow in windows
                    try
                        set end of foundText to name of appWindow as text
                    end try
                    try
                        set uiItems to entire contents of appWindow
                        repeat with uiItem in uiItems
                            try
                                set itemName to name of uiItem as text
                                if itemName is not "" then set end of foundText to itemName
                            end try
                            try
                                set itemValue to value of uiItem as text
                                if itemValue is not "" then set end of foundText to itemValue
                            end try
                            try
                                set itemDescription to description of uiItem as text
                                if itemDescription is not "" then set end of foundText to itemDescription
                            end try
                        end repeat
                    end try
                end repeat
            end tell
        end try
    end tell
    set AppleScript's text item delimiters to linefeed
    return foundText as text
end run
"""
        timeout = 8
    else:
        script = """
on run argv
    set appName to item 1 of argv
    set foundText to {}
    tell application "System Events"
        try
            tell application process appName
                repeat with appWindow in windows
                    try
                        set end of foundText to name of appWindow as text
                    end try
                    try
                        set end of foundText to value of text fields of appWindow as text
                    end try
                    try
                        set end of foundText to value of static texts of appWindow as text
                    end try
                end repeat
            end tell
        end try
    end tell
    set AppleScript's text item delimiters to linefeed
    return foundText as text
end run
"""
        timeout = 3

    try:
        completed = subprocess.run(
            ["osascript", "-e", script, app_name],
            check=False,
            capture_output=True,
            text=True,
            timeout=timeout,
        )
    except subprocess.TimeoutExpired:
        LOGGER.debug("Accessibility scrape timed out for %s", app_name)
        return []

    if completed.returncode != 0:
        LOGGER.debug("Accessibility scrape failed for %s: %s", app_name, completed.stderr.strip())
        return []

    seen: set[str] = set()
    values: list[str] = []
    for line in completed.stdout.splitlines():
        for part in line.split(", "):
            value = " ".join(part.split())
            if value and value not in seen:
                seen.add(value)
                values.append(value)
    return values


def read_recent_text(path: Path, max_bytes: int = 256_000) -> str:
    try:
        with path.open("rb") as file:
            file.seek(0, os.SEEK_END)
            size = file.tell()
            file.seek(max(size - max_bytes, 0))
            return file.read().decode("utf-8", errors="replace")
    except OSError:
        return ""


def compressor_log_activity() -> CompressorLogActivity | None:
    newest: CompressorLogActivity | None = None
    for path in COMPRESSOR_LOG_FILES:
        activity = compressor_log_activity_from_text(read_recent_text(path))
        if activity is not None:
            LOGGER.debug("Active Compressor log entry in %s: %s", path.name, activity.target)
        if activity and (newest is None or activity.started_at > newest.started_at):
            newest = activity
    return newest


def compressor_log_activity_from_text(text: str) -> CompressorLogActivity | None:
    active_start_tms: float | None = None
    active_target = ""
    active_status = do_variation()
    active_progress_percent: int | None = None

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
            active_progress_percent = None
            continue

        if active_start_tms is None or tms < active_start_tms:
            continue

        progress_percent = parse_progress_percent(message)
        if progress_percent is not None:
            active_progress_percent = progress_percent

        done_match = LOG_DONE_RE.search(message)
        if done_match:
            active_start_tms = None
            active_target = ""
            active_status = do_variation()
            active_progress_percent = None
            continue

        if "Cancelling." in message or "Processing service request end." in message:
            active_start_tms = None
            active_target = ""
            active_status = "Crucifying"
            active_progress_percent = None

    if active_start_tms is None:
        return None

    started_at = int(active_start_tms + COCOA_EPOCH_OFFSET)
    elapsed_seconds = max(int(time.time()) - started_at, 0)
    return CompressorLogActivity(
        target=active_target,
        started_at=started_at,
        elapsed_seconds=elapsed_seconds,
        progress_percent=active_progress_percent,
        status=active_status,
    )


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
    if not match:
        return ""
    return html.unescape(match.group("msg"))


def target_name_from_log_message(message: str) -> str:
    match = LOG_TARGET_RE.search(message)
    if not match:
        return ""

    target = match.group("target")
    parsed = urlparse(target)
    path = unquote(parsed.path if parsed.scheme else target)
    name = Path(path).name
    return name[:64]


def running_known_apps() -> list[str]:
    running = []
    for app_name in KNOWN_APPS:
        completed = subprocess.run(
            ["pgrep", "-x", app_name],
            check=False,
            capture_output=True,
            text=True,
        )
        if completed.returncode == 0:
            running.append(app_name)
    return running


def detect_activity(
    previous: EditingActivity | None,
    scrape_ui: bool,
    deep_ui_scrape: bool,
) -> EditingActivity | None:
    app_name, window_title = frontmost_app()
    window_title = clean_window_title(window_title)
    if app_name not in KNOWN_APPS:
        running = running_known_apps()
        if not running:
            LOGGER.debug("Compressor is not running")
            return None
        app_name = running[0]
        window_title = clean_window_title(app_window_title(app_name) or "Running in background")

    started_at = (
        previous.started_at
        if previous and previous.signature == (app_name, window_title)
        else int(time.time())
    )

    project = project_from_title(app_name, window_title)
    metadata = extract_activity_metadata(app_name, window_title, scrape_ui, deep_ui_scrape)
    activity = EditingActivity(
        app_name=app_name,
        window_title=window_title,
        started_at=metadata.get("started_at") or started_at,
        project=metadata.get("project") or project,
        elapsed_seconds=metadata.get("elapsed_seconds"),
        progress_percent=metadata.get("progress_percent"),
        status=metadata.get("status", "Snoozin'"),
    )
    LOGGER.debug("Detected Compressor activity: status=%s project=%s", activity.status, activity.project or "none")
    return activity


def clean_window_title(title: str) -> str:
    normalized = " ".join(title.split())
    if not normalized:
        return "No project window"
    return normalized[:128]


def project_from_title(app_name: str, title: str) -> str:
    if not title or title == "Running in background" or title == "No project window":
        return ""

    project = title
    for suffix in (f" - {app_name}", f" - Apple {app_name}"):
        if project.endswith(suffix):
            project = project[: -len(suffix)]

    if " - " in project:
        project = project.split(" - ", 1)[0]

    return project.strip()[:64]


def extract_activity_metadata(
    app_name: str,
    window_title: str,
    scrape_ui: bool,
    deep_ui_scrape: bool,
) -> dict[str, Any]:
    metadata: dict[str, Any] = {}

    log_activity: CompressorLogActivity | None = None
    if app_name == "Compressor":
        log_activity = compressor_log_activity()
        if log_activity is not None:
            metadata["project"] = log_activity.target
            metadata["elapsed_seconds"] = log_activity.elapsed_seconds
            metadata["started_at"] = log_activity.started_at
            metadata["status"] = log_activity.status
            if log_activity.progress_percent is not None:
                metadata["progress_percent"] = log_activity.progress_percent

    if not scrape_ui:
        return metadata

    texts = app_accessibility_text(app_name, deep=deep_ui_scrape)
    if not texts:
        return metadata

    project = best_project_name(app_name, window_title, texts)
    if project and not metadata.get("project"):
        metadata["project"] = project

    if app_name == "Compressor":
        progress_percent = best_progress_percent(texts)
        if progress_percent is not None:
            metadata["progress_percent"] = progress_percent

        elapsed = best_labeled_duration(texts, ("elapsed", "time elapsed"))
        if elapsed is not None and log_activity is None:
            metadata["elapsed_seconds"] = elapsed

    return metadata


def best_project_name(app_name: str, window_title: str, texts: list[str]) -> str:
    title_project = project_from_title(app_name, window_title)
    if title_project:
        return title_project

    ignored = {app_name, "Compressor"}
    for text in texts:
        if text in ignored:
            continue
        if TIMECODE_RE.fullmatch(text):
            continue
        if len(text) < 2 or len(text) > 64:
            continue
        lowered = text.lower()
        if any(word in lowered for word in ("button", "checkbox", "window", "toolbar")):
            continue
        return text
    return ""


def timecode_to_seconds(timecode: str) -> int | None:
    parts = re.split(r"[:;.]", timecode)
    numbers = [int(part) for part in parts if part.isdigit()]
    if len(numbers) < 2:
        return None
    if len(numbers) == 2:
        minutes, seconds = numbers
        return minutes * 60 + seconds
    hours, minutes, seconds = numbers[:3]
    return hours * 3600 + minutes * 60 + seconds


def best_progress_percent(texts: list[str]) -> int | None:
    preferred_words = ("progress", "complete", "completed", "render", "transcod", "process", "encode")
    fallback: int | None = None
    for text in texts:
        percent = parse_progress_percent(text)
        if percent is None:
            continue
        lowered = text.lower()
        if any(word in lowered for word in preferred_words):
            return percent
        if fallback is None:
            fallback = percent
    return fallback


def parse_progress_percent(text: str) -> int | None:
    match = PERCENT_RE.search(text)
    if not match:
        return None
    try:
        percent = int(float(match.group("percent")) + 0.5)
    except ValueError:
        return None
    return min(max(percent, 0), 100)


def best_labeled_duration(texts: list[str], labels: tuple[str, ...]) -> int | None:
    for text in texts:
        lowered = text.lower()
        if not any(label in lowered for label in labels):
            continue
        duration = parse_duration(text)
        if duration is not None:
            return duration
    return None


def parse_duration(text: str) -> int | None:
    timecode = TIMECODE_RE.search(text)
    if timecode:
        return timecode_to_seconds(timecode.group(0))

    for match in TIME_AMOUNT_RE.finditer(text):
        if not match.group(0).strip():
            continue
        hours = int(match.group("hours") or 0)
        minutes = int(match.group("minutes") or 0)
        seconds = int(match.group("seconds") or 0)
        total = hours * 3600 + minutes * 60 + seconds
        if total > 0:
            return total
    return None


def make_discord_activity(
    activity: EditingActivity,
    large_image: str | None,
    timestamp_mode: str,
) -> dict[str, Any]:
    app = KNOWN_APPS[activity.app_name]
    now = int(time.time())
    details = app["details"]
    state = activity.window_title

    action = activity.status or "Snoozin\'"
    if action == "Snoozin\'":
        details = "Snoozin\'"
        state = "Not Currently Rendering"
    elif activity.project:
        details = f"{action} {project_with_progress(activity)}"[:128]
        state = render_state(activity)
    else:
        details = f"{action} in Compressor"[:128]
        state = render_state(activity)

    payload: dict[str, Any] = {
        "type": ACTIVITY_WATCHING,
        "details": details,
        "state": state,
    }

    timestamps = activity_timestamps(activity, timestamp_mode, now)
    if timestamps:
        payload["timestamps"] = timestamps

    assets: dict[str, str] = {}
    if large_image:
        assets["large_image"] = large_image
        assets["large_text"] = activity.app_name
    if assets:
        payload["assets"] = assets

    return payload


def project_with_progress(activity: EditingActivity) -> str:
    if activity.progress_percent is None:
        return activity.project
    return f"{activity.project} ({activity.progress_percent}%)"


def render_state(activity: EditingActivity) -> str:
    parts = [f"Started {format_datetime(activity.started_at)}"]
    battery = battery_status()
    if battery:
        parts.append(battery)
    return " - ".join(parts)[:128]


def battery_status() -> str:
    try:
        completed = subprocess.run(
            ["pmset", "-g", "batt"],
            check=False,
            capture_output=True,
            text=True,
            timeout=3,
        )
    except subprocess.TimeoutExpired:
        LOGGER.debug("Timed out while reading battery status")
        return ""

    if completed.returncode != 0:
        LOGGER.debug("Unable to read battery status: %s", completed.stderr.strip())
        return ""

    text = " ".join(completed.stdout.split())
    percent_match = re.search(r"(\d+)%", text)
    if not percent_match:
        return ""

    percent = percent_match.group(1)
    lowered = text.lower()
    is_charging = (
        re.search(r"\bcharging\b", lowered) and "not charging" not in lowered
    ) or re.search(r"\bcharged\b", lowered) or "finishing charge" in lowered

    suffix = "Charged" if is_charging else "Remaining"
    return f"{percent}% {suffix}"


def activity_timestamps(
    activity: EditingActivity,
    timestamp_mode: str,
    now: int,
) -> dict[str, int]:
    if timestamp_mode == "off" or activity.status == "Snoozin\'":
        return {}

    if timestamp_mode == "auto":
        timestamps: dict[str, int] = {}
        if activity.elapsed_seconds is not None:
            timestamps["start"] = now - activity.elapsed_seconds
        if timestamps:
            return timestamps

    return {"start": activity.started_at}


def format_datetime(timestamp: int) -> str:
    return time.strftime("%b %-d, %-I:%M %p MST", time.localtime(timestamp))


def format_duration(seconds: int) -> str:
    seconds = max(seconds, 0)
    hours, remainder = divmod(seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    if hours:
        return f"{hours}:{minutes:02d}:{seconds:02d}"
    return f"{minutes}:{seconds:02d}"


def format_clock(timestamp: int) -> str:
    return time.strftime("%I:%M %p", time.localtime(timestamp)).lstrip("0")


def idle_activity(started_at: int, timestamp_mode: str) -> dict[str, Any]:
    running = running_known_apps()
    state = ", ".join(running) if running else "Not Currently Rendering"
    payload: dict[str, Any] = {
        "type": ACTIVITY_WATCHING,
        "details": "Snoozin\'",
        "state": state,
    }
    if timestamp_mode != "off":
        payload["timestamps"] = {"start": started_at}
    return payload

def do_variation() -> str:
    return random.choice(VERBS)

def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Send Apple Compressor render activity to Discord Rich Presence."
    )
    parser.add_argument(
        "--client-id",
        default=os.environ.get("DISCORD_CLIENT_ID"),
        help="Discord application/client ID. Can also be set with DISCORD_CLIENT_ID.",
    )
    parser.add_argument(
        "--poll",
        type=float,
        default=5.0,
        help="Seconds between activity checks. Default: 5.",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Enable debug logging.",
    )
    parser.add_argument(
        "--log-file",
        type=Path,
        help="Optional file to receive the same log output.",
    )
    parser.add_argument(
        "--idle",
        action="store_true",
        help="Legacy option; idle Compressor status is now always shown while the script is running.",
    )
    parser.add_argument(
        "--large-image",
        default=os.environ.get("DISCORD_LARGE_IMAGE"),
        help="Optional Discord application asset key for the large image.",
    )
    parser.add_argument(
        "--timestamp-mode",
        choices=("auto", "session", "off"),
        default=os.environ.get("DISCORD_TIMESTAMP_MODE", "auto"),
        help=(
            "Timestamp behavior: auto uses Compressor render timing when available, "
            "session shows time since Compressor/window was detected, off hides timestamps. "
            "Default: auto."
        ),
    )
    parser.add_argument(
        "--no-ui-scrape",
        action="store_true",
        help="Disable Accessibility/UI scraping for Compressor elapsed time text.",
    )
    parser.add_argument(
        "--deep-ui-scrape",
        action="store_true",
        help=(
            "Use the older exhaustive Accessibility scan. This can find more text, "
            "but some Compressor windows may hang long enough to hit timeouts."
        ),
    )
    return parser.parse_args()


def main() -> int:
    args = parse_args()
    configure_logging(args.verbose, args.log_file)
    if not args.client_id:
        LOGGER.error("Missing Discord client ID. Set DISCORD_CLIENT_ID or pass --client-id.")
        return 2

    discord = DiscordRichPresence(args.client_id)
    last_activity: EditingActivity | None = None
    last_sent_signature: str | None = None
    idle_started_at = int(time.time())

    try:
        discord.connect()
        LOGGER.success("Watching Compressor renders. Press Ctrl-C to stop.")

        while True:
            try:
                current = detect_activity(
                    last_activity,
                    scrape_ui=not args.no_ui_scrape,
                    deep_ui_scrape=args.deep_ui_scrape,
                )
                if current is not None:
                    payload = make_discord_activity(
                        current,
                        args.large_image,
                        args.timestamp_mode,
                    )
                    signature = payload_signature(payload)
                    last_activity = current
                else:
                    payload = idle_activity(idle_started_at, args.timestamp_mode)
                    signature = payload_signature(payload)
                    last_activity = None

                if signature != last_sent_signature:
                    discord.set_activity(payload)
                    last_sent_signature = signature
                    print_status(current, payload)

            except (DiscordIpcError, OSError, BrokenPipeError) as exc:
                LOGGER.warning("Discord connection lost: %s. Reconnecting...", exc)
                time.sleep(2)
                discord.connect()
                last_sent_signature = None
            except RuntimeError as exc:
                LOGGER.warning("Could not read the frontmost app: %s", exc)

            time.sleep(max(args.poll, 1.0))

    except KeyboardInterrupt:
        LOGGER.info("Stopping")
        try:
            discord.set_activity(None)
        except DiscordIpcError:
            pass
        return 0
    finally:
        discord.close()


def print_status(current: EditingActivity | None, payload: dict[str, Any] | None) -> None:
    if current is not None:
        LOGGER.success(
            "Discord RPC updated: details=%s state=%s",
            payload.get("details") if payload else "",
            payload.get("state") if payload else "",
        )
    elif payload is not None:
        LOGGER.success("Discord RPC idle: %s", payload["state"])
    else:
        LOGGER.success("Discord RPC cleared")

def payload_signature(payload: dict[str, Any]) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))


if __name__ == "__main__":
    raise SystemExit(main())
