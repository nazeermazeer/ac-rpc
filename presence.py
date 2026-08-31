"""Discord Rich Presence payload construction and display helpers."""

from __future__ import annotations

import json
import re
import subprocess
import time
from typing import Any

from activity import running_known_apps
from config import ACTIVITY_WATCHING, KNOWN_APPS, LOGGER
from models import EditingActivity


def make_discord_activity(activity: EditingActivity, large_image: str | None, timestamp_mode: str) -> dict[str, Any]:
    now = int(time.time())
    action = activity.status or "Snoozin'"
    if action == "Snoozin'":
        details, state = "Snoozin'", "Not Currently Rendering"
    elif activity.project:
        details, state = f"{action} {activity.project}"[:128], render_state(activity)
    else:
        details, state = f"{action} in Compressor"[:128], render_state(activity)
    payload: dict[str, Any] = {"type": ACTIVITY_WATCHING, "details": details, "state": state}
    timestamps = activity_timestamps(activity, timestamp_mode, now)
    if timestamps:
        payload["timestamps"] = timestamps
    if large_image:
        payload["assets"] = {"large_image": large_image, "large_text": activity.app_name}
    return payload


def render_state(activity: EditingActivity) -> str:
    parts = [f"Started {format_datetime(activity.started_at)}"]
    battery = battery_status()
    if battery:
        parts.append(battery)
    return " - ".join(parts)[:128]


def battery_status() -> str:
    try:
        completed = subprocess.run(["pmset", "-g", "batt"], check=False, capture_output=True, text=True, timeout=3)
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
    is_charging = (re.search(r"\bcharging\b", lowered) and "not charging" not in lowered) or re.search(r"\bcharged\b", lowered) or "finishing charge" in lowered
    return f"{percent}% {'Charged' if is_charging else 'Remaining'}"


def activity_timestamps(activity: EditingActivity, timestamp_mode: str, now: int) -> dict[str, int]:
    if timestamp_mode == "off" or activity.status == "Snoozin'":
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
    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes}:{seconds:02d}"


def format_clock(timestamp: int) -> str:
    return time.strftime("%I:%M %p", time.localtime(timestamp)).lstrip("0")


def idle_activity(started_at: int, timestamp_mode: str) -> dict[str, Any]:
    running = running_known_apps()
    payload: dict[str, Any] = {
        "type": ACTIVITY_WATCHING,
        "details": "Snoozin'",
        "state": ", ".join(running) if running else "Not Currently Rendering",
    }
    if timestamp_mode != "off":
        payload["timestamps"] = {"start": started_at}
    return payload


def payload_signature(payload: dict[str, Any]) -> str:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"))

