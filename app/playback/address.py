"""Read and replace the saved address only for the matching mpv instance."""

import json
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any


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
