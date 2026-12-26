"""Launch options and persisted connection details for mpv."""

from __future__ import annotations

import json
import os
import time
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
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.path.with_suffix(".json.tmp")
            with open(tmp, "w", encoding="utf-8") as handle:
                json.dump({"pipe": pipe, "pid": pid, "started": int(time.time())}, handle)
            os.replace(tmp, self.path)
        except OSError:
            pass

    def remove(self, pipe: str | None = None) -> None:
        try:
            if pipe is not None:
                data = self.read()
                if data and data.get("pipe") != pipe:
                    return
            self.path.unlink()
        except OSError:
            pass
