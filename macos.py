"""macOS process and Accessibility helpers."""

from __future__ import annotations

import subprocess

from config import LOGGER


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
        completed = subprocess.run(["osascript", "-e", script], check=False, capture_output=True, text=True, timeout=5)
    except subprocess.TimeoutExpired as exc:
        LOGGER.warning("Timed out while reading the frontmost app")
        raise RuntimeError("Timed out while reading the frontmost app.") from exc
    if completed.returncode != 0:
        message = completed.stderr.strip() or "AppleScript failed."
        LOGGER.warning("Unable to read frontmost app: %s", message)
        raise RuntimeError(message)
    lines = completed.stdout.splitlines()
    return (lines[0].strip() if lines else "", lines[1].strip() if len(lines) > 1 else "")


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
        completed = subprocess.run(["osascript", "-e", script, app_name], check=False, capture_output=True, text=True, timeout=5)
    except subprocess.TimeoutExpired:
        return ""
    return completed.stdout.strip() if completed.returncode == 0 else ""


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
        completed = subprocess.run(["osascript", "-e", script, app_name], check=False, capture_output=True, text=True, timeout=timeout)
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

