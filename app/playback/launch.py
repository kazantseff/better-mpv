"""Build the mpv invocation for embedded or standalone playback."""

from typing import Any

from i18n import tr

from .ipc import PlayerError


def launch_arguments(
    exe: str, pipe: str, extra_args: list[str], settings: dict[str, Any], video_handle: int | None
) -> list[str]:
    """Combine script options in one argument to prevent overwrites. Extra options can override autoload=no."""
    script_opts = ["resume_last-autoload=no"]
    cleaned: list[str] = []
    extra = list(extra_args)
    index = 0
    while index < len(extra):
        arg = extra[index]
        if isinstance(arg, str) and arg.startswith("--script-opts="):
            value = arg.split("=", 1)[1].strip()
            if value:
                script_opts.append(value)
            index += 1
        elif arg == "--script-opts" and index + 1 < len(extra):
            value = str(extra[index + 1]).strip()
            if value:
                script_opts.append(value)
            index += 2
        else:
            cleaned.append(arg)
            index += 1
    if "features" in settings:
        script_opts.append("intro_skip-enabled=" + ("yes" if settings["features"]["intro"] else "no"))
    args = [
        exe,
        f"--input-ipc-server={pipe}",
        "--force-window=yes",
        "--idle=yes",
        "--resume-playback=no",
        "--script-opts=" + ",".join(script_opts),
    ]
    args.extend(cleaned)
    if video_handle is not None:
        if not 0 < video_handle <= 0xFFFFFFFF:
            raise PlayerError(tr("Недоступна область видео"))
        args.extend(
            [
                f"--wid={video_handle}",
                "--fullscreen=no",
                "--osc=no",
                "--input-cursor=no",
                "--input-vo-keyboard=no",
            ]
        )
    return args
