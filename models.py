"""Data models shared by the activity pipeline."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class EditingActivity:
    app_name: str
    window_title: str
    started_at: int
    project: str = ""
    elapsed_seconds: int | None = None
    status: str = "Rendering"

    @property
    def signature(self) -> tuple[str, str, int | None, str]:
        return (self.app_name, self.window_title, self.elapsed_seconds, self.status)


@dataclass(frozen=True)
class CompressorLogActivity:
    target: str
    started_at: int
    elapsed_seconds: int
    status: str = "Rendering"
