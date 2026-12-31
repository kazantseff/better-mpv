"""Translate validated playback controls to mpv commands."""

import os
from typing import Any

from i18n import tr
from playback import has_label, number

from .ipc import IpcError, MpvIpc, PlayerError
from .picture import set_shader

LEVEL_LABEL = "center_levels"
LEVEL_FILTER = (f"@{LEVEL_LABEL}:lavfi=[acompressor=threshold=0.063:ratio=4:attack=5:"
                "release=300:makeup=2.5:knee=2:link=maximum:detection=rms,"
                "alimiter=limit=0.89:attack=5:release=80:level=false:latency=1]")
SUB_DEFAULTS = {
    "sub-font": "Segoe UI", "sub-font-size": 40, "sub-color": "#FFFFFF", "sub-outline-size": 2, "sub-pos": 96,
    "sub-ass-override": "force"
}
FILE_ACTIONS = frozenset("boost speed levels shader deband sub_style sub_delay seek seek_by audio subtitle night_plan "
                         "visibility subtitles_toggle skip_accept skip_cancel next_episode".split())

SIMPLE_COMMANDS = {
    "play_pause": ("cycle", "pause"),
    "mute_toggle": ("cycle", "mute"),
    "subtitles_toggle": ("cycle", "sub-visibility"),
    "blur": ("script-binding", "censor-blur-toggle"),
    "night": ("script-binding", "comfort-night-mode"),
    "sleep": ("script-binding", "comfort-sleep-timer"),
    "skip_accept": ("script-message", "intro-skip-accept"),
    "skip_cancel": ("script-message", "intro-skip-cancel"),
    "next_episode": ("script-message", "next-episode"),
}

def boost_speed(previous: float) -> int:
    return 2 if previous < 2 else 3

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
        if "://" in path or os.path.normcase(os.path.normpath(path)) != os.path.normcase(os.path.normpath(current)):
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
        elif action in SIMPLE_COMMANDS:
            ipc.command(list(SIMPLE_COMMANDS[action]))
        elif action == "shader":
            set_shader(ipc, params["name"], restore=params.get("restore", False))
        elif action == "deband":
            enabled = ipc.get_property("deband")
            if not isinstance(enabled, bool):
                raise PlayerError(tr("Дебандинг недоступен"))
            desired = params.get("enabled", not enabled)
            if desired != enabled:
                ipc.command(["set_property", "file-local-options/deband", desired])
        elif action == "pause":
            ipc.command(["set_property", "pause", bool(params.get("paused"))])
        elif action in {"speed", "boost", "end_boost"}:
            self._change_speed(ipc, action, params)
        elif action in {"seek", "seek_by", "volume", "volume_by", "audio", "subtitle"}:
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
                    ipc.command(["set_property", "speed", boost_speed(previous)])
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
        else:
            subtitle = action == "subtitle"
            raw_id = params.get("id")
            if subtitle and raw_id in (None, "", 0, "0", "no", "off", False):
                ipc.command(["set_property", "sid", "no"])
                return
            track_id = int(number(raw_id))
            if track_id <= 0:
                raise PlayerError(tr("Некорректная дорожка субтитров") if subtitle else tr("Некорректная аудиодорожка"))
            ipc.command(["set_property", "sid" if subtitle else "aid", track_id])
            if subtitle:
                ipc.command(["set_property", "sub-visibility", True])

    def _script_or_style(self, ipc, action, params):
        if action == "night_plan":
            ipc.command([
                "script-message", "night-plan", params["current"], params["path"], params["label"],
                str(params["position"])
            ])
        elif action in ("night-cancel", "night-play"):
            ipc.command(["script-message", action])
        elif action == "visibility":
            ipc.command(["set_property", "sub-visibility", params["visible"]])
        elif action == "levels":
            filters = ipc.get_property("af")
            enable = params["enabled"]
            if enable and has_label(filters,
                                    self.settings.get("comfort", {}).get("night_filter_label") or "night_mode"):
                raise PlayerError(tr("Сначала отключите ночной режим"))
            if enable != has_label(filters, LEVEL_LABEL):
                ipc.command(["af", "add" if enable else "remove", LEVEL_FILTER if enable else "@" + LEVEL_LABEL])
                if has_label(ipc.get_property("af"), LEVEL_LABEL) != enable:
                    raise PlayerError(tr("mpv не применил нормализацию"))
        elif action == "sub_delay":
            ipc.command(["set_property", "file-local-options/sub-delay", str(params["delay"])])
        elif action == "sub_style":
            self._apply_subtitles(ipc, params["style"])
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

def launch_arguments(exe: str, pipe: str, extra_args: list[str], settings: dict[str, Any],
                     video_handle: int | None) -> list[str]:
    """Combine script options in one argument to prevent overwrites. Extra options can override autoload=no."""
    script_opts = ["resume_last-autoload=no"]
    cleaned: list[str] = []
    extra = iter(extra_args)
    for arg in extra:
        if isinstance(arg, str) and arg.startswith("--script-opts="):
            value = arg.partition("=")[2].strip()
        elif arg == "--script-opts":
            try:
                value = str(next(extra)).strip()
            except StopIteration:
                cleaned.append(arg)
                break
        else:
            cleaned.append(arg)
            continue
        if value:
            script_opts.append(value)
    if video_handle is not None:
        # The embedded player owns the prompt. Standalone mpv keeps its script configuration.
        script_opts.extend(("intro_skip-enabled=yes", "intro_skip-mode=prompt", "intro_skip-show_osd=no"))
    args = [
        exe, f"--input-ipc-server={pipe}", "--force-window=yes", "--idle=yes", "--resume-playback=no",
        "--script-opts=" + ",".join(script_opts)
    ]
    # Set the level before mpv can open audio. Explicit launch arguments still win.
    volume = number(settings.get("player_volume"), -1.0)
    if 0 <= volume <= 200:
        args.append(f"--volume={volume:g}")
    if video_handle is not None:
        # Match Qt's blit presentation so scrolling the native child doesn't
        # briefly expose the controls behind the top of the video.
        args.append("--d3d11-flip=no")
    args.extend(cleaned)
    if video_handle is not None:
        if not 0 < video_handle <= 0xFFFFFFFF:
            raise PlayerError(tr("Недоступна область видео"))
        args.append(f"--wid={video_handle}")
        args.extend("--fullscreen=no --osc=no --input-cursor=no --input-vo-keyboard=no".split())
    return args
