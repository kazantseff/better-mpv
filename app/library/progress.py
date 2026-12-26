"""Shared resume and completed-watch rules for scans, live samples and mpv events."""
from collections.abc import Mapping
from typing import Any, TypedDict

from config import parse_float


class PlaybackProgress(TypedDict):
    position: float
    duration: float
    updated: float
    finished: bool


def end_threshold(settings: Mapping[str, Any]) -> float:
    return max(0.0, parse_float(settings.get("end_threshold_seconds"), 5.0))


def reached_end(position: float, duration: float, threshold: float) -> bool:
    return duration > 0 and position >= duration - threshold


def completed_watch(position: float, duration: float, threshold: float) -> bool:
    # A generous resume cutoff must not turn a partial play into a full watch.
    return reached_end(position, duration, min(threshold, 5.0, duration * 0.05))


def resume_position(episode: Mapping[str, Any] | None, threshold: float) -> float:
    progress = episode.get("progress") if episode else None
    if not progress or progress.get("finished"):
        return 0.0
    position = float(progress.get("position") or 0)
    duration = float(progress.get("duration") or 0)
    return 0.0 if reached_end(position, duration, threshold) else max(0.0, position)
