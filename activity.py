"""Activity detection and metadata extraction."""

from __future__ import annotations

import re
import subprocess
import time
from typing import Any

from compressor import compressor_log_activity
from config import KNOWN_APPS, LOGGER
from macos import app_accessibility_text, app_window_title, frontmost_app
from models import EditingActivity

TIMECODE_RE = re.compile(r"\b\d{1,2}:\d{2}(?::\d{2}(?:[;:.]\d{1,2})?)?\b")
TIME_AMOUNT_RE = re.compile(
    r"(?:(?P<hours>\d+)\s*(?:hours|hour|hrs|hr|h))?\s*"
    r"(?:(?P<minutes>\d+)\s*(?:minutes|minute|mins|min|m))?\s*"
    r"(?:(?P<seconds>\d+)\s*(?:seconds|second|secs|sec|s))?", re.IGNORECASE
)


def running_known_apps() -> list[str]:
    running = []
    for app_name in KNOWN_APPS:
        completed = subprocess.run(["pgrep", "-x", app_name], check=False, capture_output=True, text=True)
        if completed.returncode == 0:
            running.append(app_name)
    return running


def detect_activity(previous: EditingActivity | None, scrape_ui: bool, deep_ui_scrape: bool) -> EditingActivity | None:
    app_name, window_title = frontmost_app()
    window_title = clean_window_title(window_title)
    if app_name not in KNOWN_APPS:
        running = running_known_apps()
        if not running:
            LOGGER.debug("Compressor is not running")
            return None
        app_name = running[0]
        window_title = clean_window_title(app_window_title(app_name) or "Running in background")

    started_at = previous.started_at if previous and previous.signature == (app_name, window_title) else int(time.time())
    project = project_from_title(app_name, window_title)
    metadata = extract_activity_metadata(app_name, window_title, scrape_ui, deep_ui_scrape)
    activity = EditingActivity(
        app_name=app_name,
        window_title=window_title,
        started_at=metadata.get("started_at") or started_at,
        project=metadata.get("project") or project,
        elapsed_seconds=metadata.get("elapsed_seconds"),
        status=metadata.get("status", "Snoozin'"),
    )
    LOGGER.debug("Detected Compressor activity: status=%s project=%s", activity.status, activity.project or "none")
    return activity


def clean_window_title(title: str) -> str:
    normalized = " ".join(title.split())
    return normalized[:128] if normalized else "No project window"


def project_from_title(app_name: str, title: str) -> str:
    if not title or title in {"Running in background", "No project window"}:
        return ""
    project = title
    for suffix in (f" - {app_name}", f" - Apple {app_name}"):
        if project.endswith(suffix):
            project = project[:-len(suffix)]
    if " - " in project:
        project = project.split(" - ", 1)[0]
    return project.strip()[:64]


def extract_activity_metadata(app_name: str, window_title: str, scrape_ui: bool, deep_ui_scrape: bool) -> dict[str, Any]:
    metadata: dict[str, Any] = {}
    log_activity = compressor_log_activity() if app_name == "Compressor" else None
    if log_activity is not None:
        metadata.update(project=log_activity.target, elapsed_seconds=log_activity.elapsed_seconds,
                        started_at=log_activity.started_at, status=log_activity.status)
    if not scrape_ui:
        return metadata
    texts = app_accessibility_text(app_name, deep=deep_ui_scrape)
    if not texts:
        return metadata
    project = best_project_name(app_name, window_title, texts)
    if project and not metadata.get("project"):
        metadata["project"] = project
    if app_name == "Compressor" and metadata.get("elapsed_seconds") is None:
        metadata["elapsed_seconds"] = best_labeled_duration(texts, ("elapsed", "time elapsed"))
    return metadata


def best_project_name(app_name: str, window_title: str, texts: list[str]) -> str:
    title_project = project_from_title(app_name, window_title)
    if title_project:
        return title_project
    ignored = {app_name, "Compressor"}
    for text in texts:
        if text in ignored or TIMECODE_RE.fullmatch(text) or not 2 <= len(text) <= 64:
            continue
        if any(word in text.lower() for word in ("button", "checkbox", "window", "toolbar")):
            continue
        return text
    return ""


def timecode_to_seconds(timecode: str) -> int | None:
    parts = re.split(r"[:;.]", timecode)
    numbers = [int(part) for part in parts if part.isdigit()]
    if len(numbers) < 2:
        return None
    if len(numbers) == 2:
        return numbers[0] * 60 + numbers[1]
    return numbers[0] * 3600 + numbers[1] * 60 + numbers[2]


def best_labeled_duration(texts: list[str], labels: tuple[str, ...]) -> int | None:
    for text in texts:
        if any(label in text.lower() for label in labels):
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
        total = int(match.group("hours") or 0) * 3600 + int(match.group("minutes") or 0) * 60 + int(match.group("seconds") or 0)
        if total > 0:
            return total
    return None

