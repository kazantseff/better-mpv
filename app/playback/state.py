"""Normalize an mpv property batch into one consistent playback snapshot."""

from __future__ import annotations

import math
from typing import Any, NotRequired, TypedDict

from .ipc import MpvIpc


class PlayerState(TypedDict):
    running: bool
    connected: bool
    idle: bool
    path: str
    filename: str
    media_title: str
    position: float
    duration: float
    paused: bool
    speed: float
    volume: float
    mute: bool
    aid: str | int
    sid: str | int
    vid: str | int
    sub_visibility: bool
    tracks: list[dict[str, Any]]
    vf_active: bool
    af_night: bool
    sleep_active: bool
    sleep_remaining: int
    intro_skip_active: bool
    intro_skip_kind: str
    watch_time: bool
    playlist_pos: int
    playlist_count: int
    pid: int | None
    delay: NotRequired[float]
    embedded: NotRequired[bool]
    night: NotRequired[Any]
    levels: NotRequired[bool]


def default_state() -> PlayerState:
    return {
        "running": False,
        "connected": False,
        "idle": True,
        "path": "",
        "filename": "",
        "media_title": "",
        "position": 0.0,
        "duration": 0.0,
        "paused": False,
        "speed": 1.0,
        "volume": 100.0,
        "mute": False,
        "aid": "no",
        "sid": "no",
        "vid": "no",
        "sub_visibility": False,
        "tracks": [],
        "vf_active": False,
        "af_night": False,
        "sleep_active": False,
        "sleep_remaining": 0,
        "intro_skip_active": False,
        "intro_skip_kind": "",
        "watch_time": False,
        "playlist_pos": -1,
        "playlist_count": 0,
        "pid": None,
    }


def number(value: Any, default: float = 0.0) -> float:
    try:
        if value is None or isinstance(value, bool):
            return default
        number = float(value)
        return number if math.isfinite(number) else default
    except (TypeError, ValueError, OverflowError):
        return default


def has_label(filters: Any, label: str) -> bool:
    if not isinstance(filters, list):
        return False
    for item in filters:
        if isinstance(item, dict) and item.get("label") == label and item.get("enabled", True) is not False:
            return True
    return False


def read_snapshot(
    ipc: MpvIpc, *, embedded: bool, process_id: int | None, level_label: str, night_label: str
) -> PlayerState:
    prop = ipc.get_properties(
        (
            "sub-delay",
            "user-data/night-next",
            "path",
            "filename",
            "media-title",
            "idle-active",
            "time-pos",
            "duration",
            "speed",
            "volume",
            "track-list",
            "user-data/better_mpv/sleep_remaining",
            "playlist-pos",
            "playlist-count",
            "pid",
            "aid",
            "sid",
            "vid",
            "pause",
            "mute",
            "sub-visibility",
            "vf",
            "af",
            "user-data/better_mpv/sleep_active",
            "user-data/better_mpv/intro_skip_active",
            "user-data/better_mpv/intro_skip_kind",
            "user-data/better_mpv/watch_time",
        )
    ).get

    path = prop("path")
    if not isinstance(path, str):
        path = ""
    filename = prop("filename")
    if not isinstance(filename, str):
        filename = ""
    media_title = prop("media-title")
    if not isinstance(media_title, str):
        media_title = ""
    idle = bool(prop("idle-active")) or path == ""
    position = max(0.0, number(prop("time-pos"), 0.0))
    duration = max(0.0, number(prop("duration"), 0.0))
    volume = number(prop("volume"), 100.0)
    tracks_raw = prop("track-list")
    tracks: list[dict[str, Any]] = []
    if isinstance(tracks_raw, list):
        for track in tracks_raw:
            if not isinstance(track, dict) or track.get("type") not in ("audio", "sub"):
                continue
            tracks.append(
                {
                    "id": track.get("id"),
                    "type": track.get("type"),
                    "lang": track.get("lang") or "",
                    "title": track.get("title") or "",
                    "selected": bool(track.get("selected")),
                    "external": bool(track.get("external")),
                    "default": bool(track.get("default")),
                    "forced": bool(track.get("forced")),
                    "codec": track.get("codec") or "",
                }
            )

    sleep_remaining = prop("user-data/better_mpv/sleep_remaining")
    playlist_pos = prop("playlist-pos")
    playlist_count = prop("playlist-count")
    pid = prop("pid")
    aid, sid, vid = prop("aid"), prop("sid"), prop("vid")

    return {
        "embedded": embedded,
        "night": prop("user-data/night-next"),
        "running": True,
        "connected": not ipc.closed.is_set(),
        "idle": idle,
        "path": path,
        "filename": filename,
        "media_title": media_title,
        "position": position,
        "duration": duration,
        "paused": bool(prop("pause")),
        "speed": number(prop("speed"), 1.0),
        "volume": volume,
        "mute": bool(prop("mute")),
        "aid": aid if aid is not None else "no",
        "sid": sid if sid is not None else "no",
        "vid": vid if vid is not None else "no",
        "sub_visibility": bool(prop("sub-visibility")),
        "tracks": tracks,
        "vf_active": has_label(prop("vf"), "censor_blur"),
        "levels": has_label(prop("af"), level_label),
        "delay": number(prop("sub-delay")),
        "af_night": has_label(prop("af"), night_label),
        "sleep_active": bool(prop("user-data/better_mpv/sleep_active")),
        "sleep_remaining": max(0, int(number(sleep_remaining, 0.0))),
        "intro_skip_active": bool(prop("user-data/better_mpv/intro_skip_active")),
        "intro_skip_kind": str(prop("user-data/better_mpv/intro_skip_kind") or ""),
        "watch_time": bool(prop("user-data/better_mpv/watch_time")),
        "playlist_pos": int(number(playlist_pos, -1)),
        "playlist_count": int(number(playlist_count)),
        "pid": int(number(pid)) or process_id,
    }
