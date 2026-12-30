"""Normalize an mpv property batch into one consistent playback snapshot."""

from typing import TYPE_CHECKING, Any, NotRequired, TypedDict

from config import number as number

from .picture import artcnn_scale, current_shader

if TYPE_CHECKING:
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
    volume_known: NotRequired[bool]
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
    outro_end: float
    watch_time: bool
    playlist_pos: int
    playlist_count: int
    pid: int | None
    delay: NotRequired[float]
    embedded: NotRequired[bool]
    night: NotRequired[Any]
    levels: NotRequired[bool]
    shader: str
    deband: bool
    artcnnScale: bool
    pictureSupported: bool

def has_label(filters: Any, label: str) -> bool:
    return isinstance(filters, list) and any(
        isinstance(item, dict) and item.get("label") == label and item.get("enabled", True) is not False
        for item in filters)

SNAPSHOT_PROPERTIES = tuple("""sub-delay user-data/night-next path filename media-title idle-active time-pos duration
    speed volume track-list user-data/better_mpv/sleep_remaining playlist-pos playlist-count
    pid aid sid vid pause mute sub-visibility vf af user-data/better_mpv/sleep_active
    user-data/better_mpv/intro_skip_active user-data/better_mpv/intro_skip_kind user-data/better_mpv/outro
    user-data/better_mpv/watch_time current-vo glsl-shaders deband width height osd-dimensions""".split())

def read_snapshot(ipc: "MpvIpc", *, embedded: bool, process_id: int | None, level_label: str,
                  night_label: str) -> PlayerState:
    props = ipc.get_properties(SNAPSHOT_PROPERTIES)
    state = _snapshot(props, running=True, connected=not ipc.closed.is_set(), process_id=process_id,
                      night_label=night_label)
    state["embedded"] = embedded
    state["night"] = props.get("user-data/night-next")
    state["levels"] = has_label(props.get("af"), level_label)
    state["delay"] = number(props.get("sub-delay"))
    return state

def default_state() -> PlayerState:
    return _snapshot({}, running=False, connected=False, process_id=None, night_label="")

def _snapshot(props: dict[str, Any], *, running: bool, connected: bool, process_id: int | None,
              night_label: str) -> PlayerState:
    prop = props.get

    def text(key: str) -> str:
        value = prop(key)
        return value if isinstance(value, str) else ""

    def track_id(key: str) -> str | int:
        value = prop(key)
        return value if value is not None else "no"

    def user_data(key: str) -> Any:
        return prop(f"user-data/better_mpv/{key}")

    path = text("path")
    idle = bool(prop("idle-active")) or path == ""
    position = max(0.0, number(prop("time-pos"), 0.0))
    duration = max(0.0, number(prop("duration"), 0.0))
    volume = number(prop("volume"), -1.0)

    tracks = prop("track-list")
    visible_tracks = [{
        "id": track.get("id"), "type": track["type"],
        **{key: track.get(key) or ""
           for key in ("lang", "title", "codec")},
        **{key: bool(track.get(key))
           for key in ("selected", "external", "default", "forced")}
    } for track in (tracks if isinstance(tracks, list) else [])
                      if isinstance(track, dict) and track.get("type") in ("audio", "sub")]
    sleep_remaining = max(0, int(number(user_data("sleep_remaining"), 0.0)))
    skip_active = bool(user_data("intro_skip_active"))
    skip_kind = str(user_data("intro_skip_kind") or "")
    outro = user_data("outro")
    outro_end = number(outro.get("finish")) if isinstance(outro, dict) and outro.get("path") == path else 0.0
    return PlayerState(running=running, connected=connected, idle=idle, path=path, filename=text("filename"),
                       media_title=text("media-title"), position=position, duration=duration,
                       paused=bool(prop("pause")), speed=number(prop("speed"), 1.0),
                       volume=volume if volume >= 0 else 100.0, volume_known=volume >= 0,
                       mute=bool(prop("mute")), aid=track_id("aid"), sid=track_id("sid"), vid=track_id("vid"),
                       sub_visibility=bool(prop("sub-visibility")), tracks=visible_tracks, deband=bool(prop("deband")),
                       vf_active=has_label(prop("vf"), "censor_blur"), af_night=has_label(prop("af"), night_label),
                       shader=current_shader(prop("glsl-shaders")), artcnnScale=artcnn_scale(props),
                       pictureSupported=text("current-vo") in ("gpu", "gpu-next") and number(prop("width")) > 0,
                       sleep_active=bool(user_data("sleep_active")), sleep_remaining=sleep_remaining,
                       intro_skip_active=skip_active, intro_skip_kind=skip_kind, outro_end=outro_end,
                       watch_time=bool(user_data("watch_time")), playlist_pos=int(number(prop("playlist-pos"), -1)),
                       playlist_count=int(number(prop("playlist-count"))), pid=int(number(prop("pid"))) or process_id)
