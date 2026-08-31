"""Discord local IPC client."""

from __future__ import annotations

import json
import os
import socket
import struct
import uuid
from pathlib import Path
from typing import Any

from config import LOGGER, OP_CLOSE, OP_FRAME, OP_HANDSHAKE


class DiscordIpcError(RuntimeError):
    pass


def discord_ipc_paths() -> list[Path]:
    roots = [os.environ.get("XDG_RUNTIME_DIR"), os.environ.get("TMPDIR"), "/tmp", "/var/tmp"]
    return [Path(root) / f"discord-ipc-{index}" for root in roots if root for index in range(10)]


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
        raise DiscordIpcError("Could not connect to Discord. Make sure the Discord desktop app is running.") from last_error

    def set_activity(self, activity: dict[str, Any] | None) -> None:
        self._send(OP_FRAME, {
            "cmd": "SET_ACTIVITY",
            "args": {"pid": os.getpid(), "activity": activity},
            "nonce": str(uuid.uuid4()),
        })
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
        op, length = struct.unpack("<II", self._recv_exact(8))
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
