#!/usr/bin/env python3
"""Publish Apple Compressor render activity to Discord Rich Presence."""

from __future__ import annotations

import argparse
import os
import time
from pathlib import Path

from activity import detect_activity
from config import LOGGER, configure_logging
from discord_ipc import DiscordIpcError, DiscordRichPresence
from models import EditingActivity
from presence import idle_activity, make_discord_activity, payload_signature


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Send Apple Compressor render activity to Discord Rich Presence."
    )
    parser.add_argument("--client-id", default=os.environ.get("DISCORD_CLIENT_ID"),
                        help="Discord application/client ID. Can also be set with DISCORD_CLIENT_ID.")
    parser.add_argument("--poll", type=float, default=5.0,
                        help="Seconds between activity checks. Default: 5.")
    parser.add_argument("--verbose", action="store_true", help="Enable debug logging.")
    parser.add_argument("--log-file", type=Path, help="Optional file to receive the same log output.")
    parser.add_argument("--idle", action="store_true",
                        help="Legacy option; idle Compressor status is always shown while running.")
    parser.add_argument("--large-image", default=os.environ.get("DISCORD_LARGE_IMAGE"),
                        help="Optional Discord application asset key for the large image.")
    parser.add_argument("--timestamp-mode", choices=("auto", "session", "off"),
                        default=os.environ.get("DISCORD_TIMESTAMP_MODE", "auto"),
                        help="Timestamp behavior: auto, session, or off. Default: auto.")
    parser.add_argument("--no-ui-scrape", action="store_true",
                        help="Disable Accessibility/UI scraping for Compressor elapsed time text.")
    parser.add_argument("--deep-ui-scrape", action="store_true",
                        help="Use the exhaustive Accessibility scan; it may be slower.")
    return parser.parse_args()


def print_status(current: EditingActivity | None, payload: dict[str, object] | None) -> None:
    if current is not None:
        LOGGER.success("Discord RPC updated: details=%s state=%s",
                       payload.get("details") if payload else "",
                       payload.get("state") if payload else "")
    elif payload is not None:
        LOGGER.success("Discord RPC idle: %s", payload["state"])
    else:
        LOGGER.success("Discord RPC cleared")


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
                current = detect_activity(last_activity, scrape_ui=not args.no_ui_scrape,
                                          deep_ui_scrape=args.deep_ui_scrape)
                if current is not None:
                    payload = make_discord_activity(current, args.large_image, args.timestamp_mode)
                    last_activity = current
                else:
                    payload = idle_activity(idle_started_at, args.timestamp_mode)
                    last_activity = None

                signature = payload_signature(payload)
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


if __name__ == "__main__":
    raise SystemExit(main())
