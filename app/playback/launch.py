"""Launch options and persisted connection details for mpv."""

from __future__ import annotations

import json
import time
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from i18n import tr

from .ipc import PlayerError


def launch_arguments(
    exe: str, pipe: str, extra_args: list[str], settings: dict[str, Any], video_handle: int | None
) -> list[str]:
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
    if "features" in settings:
        script_opts.append("intro_skip-enabled=" + ("yes" if settings["features"]["intro"] else "no"))
    args = [
        exe,
        f"--input-ipc-server={pipe}",
        "--force-window=yes",
        "--idle=yes",
        "--resume-playback=no",
        "--script-opts=" + ",".join(script_opts),
        *cleaned,
    ]
    if video_handle is not None:
        if not 0 < video_handle <= 0xFFFFFFFF:
            raise PlayerError(tr("Недоступна область видео"))
        args.append(f"--wid={video_handle}")
        args.extend("--fullscreen=no --osc=no --input-cursor=no --input-vo-keyboard=no".split())
    return args


@dataclass(frozen=True, slots=True)
class PlayerAddress:
    path: Path

    def read(self) -> dict[str, Any] | None:
        try:
            with open(self.path, "r", encoding="utf-8-sig") as handle:
                data = json.load(handle)
            return data if isinstance(data, dict) else None
        except (OSError, ValueError, RecursionError):
            return None

    def write(self, pipe: str, pid: int | None) -> None:
        with suppress(OSError):
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(dict(pipe=pipe, pid=pid, started=int(time.time()))), encoding="utf-8")
            tmp.replace(self.path)

    def remove(self, pipe: str | None = None) -> None:
        with suppress(OSError):
            data = self.read() if pipe is not None else None
            if not data or data.get("pipe") == pipe:
                self.path.unlink(missing_ok=True)
