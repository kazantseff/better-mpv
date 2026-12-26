"""Publish player snapshots and synchronize media titles."""

from __future__ import annotations

import os
import threading
from dataclasses import dataclass
from typing import Any

import viewmodel as vm
from desktop.navigation import Headings
from desktop.state import PlaybackSession, ViewState, WindowContext
from desktop.status import StatusController
from library.presentation import CardPresenter
from media import normalize_key
from metadata.requests import MetadataRequests
from personal import Preferences
from playback.controls import CommandDispatcher, PlaybackControls
from playback.state import PlayerState
from player import PlayerError, PlayerManager
from tmdb import MetadataService
from views.models import PlayerView


@dataclass(eq=False)
class MediaTitles:
    window: WindowContext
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
        current = self.session.view.get("current")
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
        if self.window.lifetime.closing:
            return
        job = self.desired()
        path, title = job
        if not path or not title:
            return
        with self.media_title_lock:
            if self.window.lifetime.closing:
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
                if self.window.lifetime.closing or seq != self.media_title_seq:
                    return
            try:
                ok = self.player_manager.set_media_title(path, title)
            except (PlayerError, RuntimeError, OSError):
                self.window.logger.debug("Could not update mpv title", exc_info=True)
                ok = False
            with self.media_title_lock:
                if self.window.lifetime.closing or seq != self.media_title_seq:
                    return
                if self.media_title_pending == job:
                    self.media_title_pending = None
                if ok:
                    self.media_title_sent = job
                else:
                    try:
                        self.window.logger.debug("media title was not applied")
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


@dataclass(eq=False)
class PlayerPresenter:
    window: WindowContext
    state: ViewState
    cards: CardPresenter
    commands: CommandDispatcher
    controls: PlaybackControls
    headings: Headings
    lookups: MetadataRequests
    player_manager: PlayerManager
    preferences: Preferences
    status_page: StatusController
    titles: MediaTitles
    tmdb: MetadataService

    def __post_init__(self) -> None:
        self.panel_source = self.state.session.view

    def playback_episodes(self):
        current = self.state.session.view.get("current")
        if not current:
            return []
        show = self.state.catalog.cards.get(current.get("showId") or "")
        if not show:
            return []
        return [
            self.cards.display_episode(episode)
            for season in show.get("seasons", [])
            for episode in season["episodes"]
        ]

    def player_snapshot(self) -> PlayerView:
        view = vm.build_player_view(self.state.session.raw, self.state.catalog.playable, self.tmdb)
        current = view.get("current")
        if (
            not self.preferences.features["spoilers"]
            or not current
            or not current.get("inLibrary")
            or current["kind"] == "movie"
        ):
            return view
        episode_match = self.state.catalog.playable[normalize_key(current["path"])]

        def hidden(episode):
            return (
                episode
                and not (episode.get("progress") or {}).get("finished")
                and normalize_key(episode["path"]) not in self.state.catalog.revealed
            )

        if hidden(episode_match["episode"]):
            current.update(
                {
                    "episodeTitle": "",
                    "stillUrl": "",
                    "filename": "",
                    "subtitle": current["label"],
                    "hasRating": False,
                    "ratingText": "",
                    "ratingVotes": 0,
                    "rating": 0,
                    "ratingSource": "",
                }
            )
        if current["next"] and hidden(episode_match.get("next")):
            current["next"].update({"title": "", "filename": ""})
            view["nextLabel"] = current["next"]["label"]
        return view

    @property
    def playback_summary(self) -> dict[str, Any]:
        return {
            field_name: self.state.session.view.get(field_name)
            for field_name in ("running", "connected", "paused", "idle", "current")
        }

    @property
    def player_time(self) -> dict[str, Any]:
        return {
            key: self.state.session.view[key]
            for key in ("position", "positionText", "duration", "remainingText")
        }

    @property
    def player_panel(self) -> dict[str, Any]:
        return {
            key: value
            for key, value in self.state.session.view.items()
            if key not in ("tracks", "position", "positionText", "remainingText")
        }

    @property
    def player_indicator(self) -> dict[str, Any]:
        return self.playback_summary

    def notify_panel(self) -> None:
        # Position updates can reuse artwork, menus and tracks.
        if self.panel_source is not self.state.session.view:
            self.panel_source = self.state.session.view
            self.window.events.player_panel_changed.emit()

    def refresh(self) -> None:
        view = self.player_snapshot()
        if view != self.state.session.view:
            self.state.session.view = view
            self.window.events.player_changed.emit()
            self.headings.refresh()
            self.titles.sync()

    def update_time_only(self, raw: PlayerState) -> bool:
        session = self.state.session
        if raw.get("position") == session.raw.get("position"):
            return False
        previous = session.raw.copy()
        previous["position"] = raw["position"]
        if previous != raw:
            return False
        session.raw = raw
        session.view = vm.with_position(session.view, raw.get("position"))
        self.panel_source = session.view
        self.window.events.player_changed.emit()
        return True

    def sync(self) -> None:
        session = self.state.session
        try:
            raw = self.player_manager.state()
        except (PlayerError, OSError):
            self.window.logger.exception("player state unavailable")
            return
        if raw == session.raw:
            return
        if self.update_time_only(raw):
            return
        previous = session.raw
        old_playing_path = (
            previous.get("path") if (previous.get("running") and not previous.get("idle")) else ""
        )
        old_idle = previous.get("idle")
        old_paused = previous.get("paused")
        old_running = bool(previous.get("running"))
        session.raw = raw
        session.view = self.player_snapshot()
        self.window.events.player_changed.emit()
        self.headings.refresh()
        self.lookups.request_current_episode_ratings(raw)
        new_playing_path = raw.get("path") if (raw.get("running") and not raw.get("idle")) else ""
        playing_changed = old_playing_path != new_playing_path or old_running != bool(raw.get("running"))
        if playing_changed:
            self.controls.cancel_hold()
            self.titles.sync(force=True)
        else:
            self.titles.sync()
        if playing_changed:
            self.commands.playback_changed(bool(raw.get("running")), bool(old_playing_path))
            self.state.scan.schedule(600)
        if self.state.location.page == "status" and (
            old_running != bool(raw.get("running"))
            or old_idle != raw.get("idle")
            or old_paused != raw.get("paused")
        ):
            self.status_page.refresh()
