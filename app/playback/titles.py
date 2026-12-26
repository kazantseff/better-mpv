"""Serialize media title changes and reject stale playback requests."""

from __future__ import annotations

import logging
import os
import threading
from dataclasses import dataclass

from desktop.state import Lifetime, PlaybackSession
from player import PlayerError, PlayerManager


@dataclass(eq=False, kw_only=True)
class MediaTitles:
    lifetime: Lifetime
    logger: logging.Logger
    player_manager: PlayerManager
    session: PlaybackSession

    def __post_init__(self) -> None:
        self.media_title_lock = threading.Lock()
        self.media_title_apply_lock = threading.Lock()
        self.media_title_seq = 0
        self.media_title_sent: tuple[str, str] | None = None
        self.media_title_pending: tuple[str, str] | None = None

    def desired(self) -> tuple[str, str]:
        """Build the mpv title from the series, episode code and episode title."""
        path = self.playing_path()
        if not path:
            return "", ""
        current = self.session.view.get("current") or {}
        if not isinstance(current, dict) or not current.get("inLibrary"):
            return "", ""
        if not self.same_path(path, str(current.get("path") or "")):
            return "", ""
        show_title = str(current.get("showTitle") or "").strip()
        if not show_title:
            return "", ""
        if current.get("kind") == "movie":
            title = show_title
            year = str(current.get("yearText") or "").strip()
            if year and year not in title:
                title = f"{title} ({year})"
            return path, title
        parts = [show_title]
        label = str(current.get("label") or "").strip()
        if label:
            parts.append(label)
        episode_title = str(current.get("episodeTitle") or "").strip()
        if episode_title:
            parts.append(episode_title)
        return path, " · ".join(parts)

    def sync(self, force: bool = False) -> None:
        if self.lifetime.closing:
            return
        job = self.desired()
        path, title = job
        if not path or not title:
            return
        with self.media_title_lock:
            if self.lifetime.closing:
                return
            if not force and (job == self.media_title_sent or job == self.media_title_pending):
                return
            self.media_title_seq += 1
            seq = self.media_title_seq
            self.media_title_pending = job
        threading.Thread(
            target=self.apply,
            args=(job, seq),
            name="native-media-title",
            daemon=True,
        ).start()

    def apply(self, job: tuple[str, str], seq: int) -> None:
        path, title = job
        ok = False
        with self.media_title_apply_lock:
            with self.media_title_lock:
                if self.lifetime.closing or seq != self.media_title_seq:
                    return
            try:
                ok = self.player_manager.set_media_title(path, title)
            except (PlayerError, RuntimeError, OSError):
                self.logger.debug("Could not update mpv title", exc_info=True)
                ok = False
            with self.media_title_lock:
                if self.lifetime.closing or seq != self.media_title_seq:
                    return
                if self.media_title_pending == job:
                    self.media_title_pending = None
                if ok:
                    self.media_title_sent = job
                else:
                    try:
                        self.logger.debug("media title was not applied")
                    except (RuntimeError, OSError):
                        pass

    @staticmethod
    def same_path(first: str, second: str) -> bool:
        first = str(first or "")
        second = str(second or "")
        if not first or not second:
            return first == second
        return os.path.normcase(os.path.normpath(first)) == os.path.normcase(os.path.normpath(second))

    def playing_path(self) -> str:
        raw = self.session.raw
        if not raw.get("running") or raw.get("idle"):
            return ""
        path = raw.get("path")
        if not isinstance(path, str) or not path or "://" in path:
            return ""
        return path

    def cancel(self) -> None:
        with self.media_title_lock:
            self.media_title_seq += 1
            self.media_title_pending = None
