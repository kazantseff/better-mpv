"""Accumulate wall time from consecutive player samples when no mpv ledger is active."""

import time
import uuid
from collections.abc import Callable
from datetime import date
from typing import Any, NamedTuple, TypedDict

from library.progress import completed_watch, end_threshold
from media import normalize_key


class Observation(NamedTuple):
    clock: float
    position: float
    paused: bool


class LiveSession(TypedDict):
    id: int | None
    path: str
    series: str
    title: str
    playback: str
    source_id: str
    label: str
    started: float
    seconds: float
    day: str
    finished: bool
    saved: float
    position: float
    duration: float
    updated: float


class SessionSampler:
    def __init__(self, settings: dict[str, Any], persist: Callable[[LiveSession], int | None]):
        self.settings = settings
        self.persist = persist
        self.current: LiveSession | None = None
        self.last: Observation | None = None

    def reset(self) -> None:
        self.current = None
        self.last = None

    def finish(self) -> bool:
        changed = self.flush()
        self.reset()
        return changed

    def sample(self, raw, episode_match, title, now=None):
        """Credit wall time only for consecutive moving, unpaused samples."""
        now = time.monotonic() if now is None else now
        day = date.today().isoformat()
        active = episode_match and raw.get("connected") and not raw.get("idle")
        path = normalize_key(raw["path"]) if active else ""
        position = raw.get("position", 0)
        changed = False
        playback = None
        if self.current and (self.current["path"] != path or self.current["day"] != day):
            if self.current["path"] == path:
                playback = self.current["playback"]
            changed = self.flush()
            self.reset()
        if not active:
            return changed
        if not self.current:
            playback = playback or uuid.uuid4().hex
            self.current = LiveSession(
                path=path,
                series=episode_match["show"]["id"],
                title=title,
                playback=playback,
                source_id=f"local:{playback}|{day}",
                label=episode_match["episode"]["label"],
                started=time.time(),
                seconds=0.0,
                day=day,
                finished=False,
                id=None,
                saved=0.0,
                position=position,
                duration=raw.get("duration", 0),
                updated=0.0,
            )
        session = self.current
        if self.last and self.last.position == position and self.last.paused == raw.get("paused"):
            return changed
        if self.last and not self.last.paused and not raw.get("paused"):
            delta = now - self.last.clock
            if 0 < delta <= 2 and 0 < position - self.last.position <= 4 * delta + 0.3:
                session["seconds"] += delta
                session["position"] = position
                session["duration"] = raw.get("duration", 0)
                session["updated"] = time.time()
                session["finished"] = completed_watch(
                    position, session["duration"], end_threshold(self.settings)
                )
        if session["seconds"] == 0:
            session["started"] = time.time()
        self.last = Observation(now, position, bool(raw.get("paused")))
        if session["seconds"] - session["saved"] >= 10 or raw.get("paused"):
            changed = self.flush() or changed
        return changed

    def flush(self):
        session = self.current
        if not session or session["seconds"] < 1 or session["seconds"] == session["saved"]:
            return False
        session_id = self.persist(session)
        session["id"] = session_id
        session["saved"] = session["seconds"]
        return True
