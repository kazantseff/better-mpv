"""Normalize an mpv property batch into one consistent playback snapshot."""

from __future__ import annotations

from typing import Any, NotRequired, TypedDict

from config import number as number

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


def has_label(filters: Any, label: str) -> bool:
    return isinstance(filters, list) and any(
        isinstance(item, dict) and item.get("label") == label and item.get("enabled", True) is not False
        for item in filters
    )


SNAPSHOT_PROPERTIES = tuple(
    """sub-delay user-data/night-next path filename media-title idle-active time-pos duration
    speed volume track-list user-data/better_mpv/sleep_remaining playlist-pos playlist-count
    pid aid sid vid pause mute sub-visibility vf af user-data/better_mpv/sleep_active
    user-data/better_mpv/intro_skip_active user-data/better_mpv/intro_skip_kind
    user-data/better_mpv/watch_time""".split()
)


def read_snapshot(
    ipc: MpvIpc, *, embedded: bool, process_id: int | None, level_label: str, night_label: str
) -> PlayerState:
    props = ipc.get_properties(SNAPSHOT_PROPERTIES)
    state = _snapshot(
        props, running=True, connected=not ipc.closed.is_set(), process_id=process_id, night_label=night_label
    )
    state["embedded"] = embedded
    state["night"] = props.get("user-data/night-next")
    state["levels"] = has_label(props.get("af"), level_label)
    state["delay"] = number(props.get("sub-delay"))
    return state


def default_state() -> PlayerState:
    return _snapshot({}, running=False, connected=False, process_id=None, night_label="")


def _snapshot(
    props: dict[str, Any], *, running: bool, connected: bool, process_id: int | None, night_label: str
) -> PlayerState:
    prop = props.get

    def text(key: str) -> str:
        value = prop(key)
        return value if isinstance(value, str) else ""

    path = text("path")
    idle = bool(prop("idle-active")) or path == ""
    position = max(0.0, number(prop("time-pos"), 0.0))
    duration = max(0.0, number(prop("duration"), 0.0))
    volume = number(prop("volume"), 100.0)
    tracks = prop("track-list")
    aid, sid, vid = prop("aid"), prop("sid"), prop("vid")

    return {
        "running": running,
        "connected": connected,
        "idle": idle,
        "path": path,
        "filename": text("filename"),
        "media_title": text("media-title"),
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
        "tracks": [
            {
                "id": track.get("id"),
                "type": track["type"],
                **{key: track.get(key) or "" for key in ("lang", "title", "codec")},
                **{key: bool(track.get(key)) for key in ("selected", "external", "default", "forced")},
            }
            for track in (tracks if isinstance(tracks, list) else [])
            if isinstance(track, dict) and track.get("type") in ("audio", "sub")
        ],
        "vf_active": has_label(prop("vf"), "censor_blur"),
        "af_night": has_label(prop("af"), night_label),
        "sleep_active": bool(prop("user-data/better_mpv/sleep_active")),
        "sleep_remaining": max(0, int(number(prop("user-data/better_mpv/sleep_remaining"), 0.0))),
        "intro_skip_active": bool(prop("user-data/better_mpv/intro_skip_active")),
        "intro_skip_kind": str(prop("user-data/better_mpv/intro_skip_kind") or ""),
        "watch_time": bool(prop("user-data/better_mpv/watch_time")),
        "playlist_pos": int(number(prop("playlist-pos"), -1)),
        "playlist_count": int(number(prop("playlist-count"))),
        "pid": int(number(prop("pid"))) or process_id,
    }
