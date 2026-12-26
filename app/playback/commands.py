"""Translate validated playback controls to mpv commands."""

from __future__ import annotations

import os
from typing import Any

from i18n import tr

from .ipc import IpcError, MpvIpc, PlayerError
from .state import has_label, number

LEVEL_LABEL = "center_levels"
LEVEL_FILTER = (
    f"@{LEVEL_LABEL}:lavfi=[acompressor=threshold=0.063:ratio=4:attack=5:"
    "release=300:makeup=2.5:knee=2:link=maximum:detection=rms,"
    "alimiter=limit=0.89:attack=5:release=80:level=false:latency=1]"
)
SUB_DEFAULTS = {
    "sub-font": "Segoe UI",
    "sub-font-size": 40,
    "sub-color": "#FFFFFF",
    "sub-outline-size": 2,
    "sub-pos": 96,
    "sub-ass-override": "force",
}
FILE_ACTIONS = frozenset(
    {
        "boost",
        "speed",
        "levels",
        "sub_style",
        "sub_delay",
        "seek",
        "seek_by",
        "audio",
        "subtitle",
        "night_plan",
        "visibility",
        "subtitles_toggle",
        "skip_accept",
        "skip_cancel",
        "next_episode",
    }
)


class PlayerCommands:
    def __init__(self, settings: dict[str, Any]):
        self.settings = settings
        self._before_boost: float | None = None

    def reset(self) -> None:
        """A reconnected player has its own speed and holds no prior boost."""
        self._before_boost = None

    @staticmethod
    def check_path(ipc: MpvIpc, path: str | None) -> None:
        # Polling may lag. Check the current file directly with mpv
        # before applying a command for the item shown at click time.
        current = ipc.get_property("path")
        if not path or not isinstance(current, str) or not current:
            raise PlayerError(tr("Файл в плеере уже сменился"))
        if path == current:
            return
        if "://" in path or os.path.normcase(os.path.normpath(path)) != os.path.normcase(
            os.path.normpath(current)
        ):
            raise PlayerError(tr("Файл в плеере уже сменился"))

    def send_language(self, ipc: MpvIpc) -> None:
        if "language" in self.settings:
            ipc.send(["set_property", "user-data/better_mpv/language", self.settings["language"]])

    def end_boost(self, ipc):
        if self._before_boost is not None:
            ipc.command(["set_property", "speed", self._before_boost])
            self._before_boost = None

    def dispatch(self, ipc: MpvIpc, action: str, params: dict[str, Any]) -> None:
        if action == "language":
            self.send_language(ipc)
        elif action == "keypress":
            ipc.command(["keypress", params["key"]])
        elif action == "play_pause":
            ipc.command(["cycle", "pause"])
        elif action == "pause":
            ipc.command(["set_property", "pause", bool(params.get("paused"))])
        elif action in {"speed", "boost", "end_boost"}:
            self._change_speed(ipc, action, params)
        elif action in {"seek", "seek_by", "volume", "volume_by", "mute_toggle", "audio", "subtitle"}:
            self._change_media(ipc, action, params)
        else:
            self._script_or_style(ipc, action, params)

    def _change_speed(self, ipc, action, params):
        if action == "speed":
            value = number(params.get("value"))
            if not 0.5 <= value <= 3:
                raise PlayerError(tr("Введите скорость от 0,5 до 3"))
            ipc.command(["set_property", "speed", value])
            self._before_boost = None
        elif action == "boost":
            if self._before_boost is None:
                previous = number(ipc.get_property("speed"), 1.0)
                if previous < 3:
                    ipc.command(["set_property", "speed", 2.0 if previous < 2 else 3.0])
                    self._before_boost = previous
        elif action == "end_boost":
            self.end_boost(ipc)

    def _change_media(self, ipc, action, params):
        if action == "seek":
            position = max(0.0, number(params.get("position"), 0.0))
            ipc.command(["seek", f"{position:.3f}", "absolute+exact"])
        elif action == "seek_by":
            delta = number(params.get("delta"), 0.0)
            ipc.command(["seek", f"{delta:.3f}", "relative+exact"])
        elif action == "volume":
            value = max(0.0, min(200.0, number(params.get("value"), 100.0)))
            ipc.command(["set_property", "volume", round(value, 2)])
        elif action == "volume_by":
            # Apply repeats against mpv's current volume, even between UI updates.
            ipc.command(["add", "volume", number(params.get("delta"), 0.0)])
        elif action == "mute_toggle":
            ipc.command(["cycle", "mute"])
        elif action == "audio":
            track_id = int(number(params.get("id"), 0))
            if track_id <= 0:
                raise PlayerError(tr("Некорректная аудиодорожка"))
            ipc.command(["set_property", "aid", track_id])
        elif action == "subtitle":
            raw_id = params.get("id")
            if raw_id in (None, "", 0, "0", "no", "off", False):
                ipc.command(["set_property", "sid", "no"])
            else:
                track_id = int(number(raw_id, 0))
                if track_id <= 0:
                    raise PlayerError(tr("Некорректная дорожка субтитров"))
                ipc.command(["set_property", "sid", track_id])
                ipc.command(["set_property", "sub-visibility", True])

    def _script_or_style(self, ipc, action, params):
        if action == "night_plan":
            ipc.command(
                [
                    "script-message",
                    "night-plan",
                    params["current"],
                    params["path"],
                    params["label"],
                    str(params["position"]),
                ]
            )
        elif action in ("night-cancel", "night-play"):
            ipc.command(["script-message", action])
        elif action == "visibility":
            ipc.command(["set_property", "sub-visibility", params["visible"]])
        elif action == "subtitles_toggle":
            ipc.command(["cycle", "sub-visibility"])
        elif action == "blur":
            ipc.command(["script-binding", "censor-blur-toggle"])
        elif action == "levels":
            filters = ipc.get_property("af")
            enable = params["enabled"]
            if enable and has_label(
                filters, self.settings.get("comfort", {}).get("night_filter_label") or "night_mode"
            ):
                raise PlayerError(tr("Сначала отключите ночной режим"))
            if enable != has_label(filters, LEVEL_LABEL):
                ipc.command(
                    ["af", "add" if enable else "remove", LEVEL_FILTER if enable else "@" + LEVEL_LABEL]
                )
                if has_label(ipc.get_property("af"), LEVEL_LABEL) != enable:
                    raise PlayerError(tr("mpv не применил нормализацию"))
        elif action == "sub_delay":
            ipc.command(["set_property", "file-local-options/sub-delay", str(params["delay"])])
        elif action == "sub_style":
            self._apply_subtitles(ipc, params["style"])
        elif action == "night":
            ipc.command(["script-binding", "comfort-night-mode"])
        elif action == "sleep":
            ipc.command(["script-binding", "comfort-sleep-timer"])
        elif action == "skip_accept":
            ipc.command(["script-message", "intro-skip-accept"])
        elif action == "skip_cancel":
            ipc.command(["script-message", "intro-skip-cancel"])
        elif action == "next_episode":
            ipc.command(["script-message", "next-episode"])
        else:
            raise PlayerError(tr("Неизвестное действие: {}").format(action))

    def _apply_subtitles(self, ipc, style):
        # Preserve the loaded file's own style, even across a control center reconnect.
        tag = "user-data/center-sub-defaults"
        path = ipc.get_property("path")
        baseline = ipc.get_property(tag)
        if not isinstance(baseline, dict) or baseline.get("path") != path:
            if not style:
                return
            baseline = dict(path=path, values=ipc.get_properties(tuple(SUB_DEFAULTS)))
            ipc.command(["set_property", tag, baseline])
        values = style or baseline["values"]
        try:
            for name in SUB_DEFAULTS:
                if values.get(name) is not None:
                    self.check_path(ipc, path)
                    ipc.command(["set_property", "file-local-options/" + name, str(values[name])])
        except IpcError:
            self.check_path(ipc, path)
            for name in SUB_DEFAULTS:
                if baseline["values"].get(name) is not None:
                    ipc.send(["set_property", "file-local-options/" + name, str(baseline["values"][name])])
            raise
        if not style:
            ipc.command(["set_property", tag, {}])
