"""Publish player state and update elapsed time independently."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

import viewmodel as vm
from desktop.events import WindowEvents
from desktop.headings import Headings
from desktop.state import CatalogState, NavigationState, PlaybackSession, ScanState
from desktop.status import StatusController
from library.cards import CardPresenter
from media import normalize_key
from metadata.requests import MetadataRequests
from personal import Preferences
from playback.controls import PlaybackControls
from playback.dispatch import CommandDispatcher
from playback.state import PlayerState
from playback.titles import MediaTitles
from player import PlayerError, PlayerManager
from tmdb import MetadataService
from views.models import PlayerView


@dataclass(eq=False, kw_only=True)
class PlayerPresenter:
    cards: CardPresenter
    catalog: CatalogState
    commands: CommandDispatcher
    controls: PlaybackControls
    events: WindowEvents
    headings: Headings
    location: NavigationState
    logger: logging.Logger
    lookups: MetadataRequests
    player_manager: PlayerManager
    preferences: Preferences
    scan_state: ScanState
    session: PlaybackSession
    status_page: StatusController
    titles: MediaTitles
    tmdb: MetadataService

    def __post_init__(self) -> None:
        self.panel_source = self.session.view

    def playback_episodes(self):
        current = self.session.view.get("current")
        if not current:
            return []
        show = self.catalog.cards.get(current.get("showId") or "")
        if not show:
            return []
        return [
            self.cards.display_episode(episode)
            for season in show.get("seasons", [])
            for episode in season["episodes"]
        ]

    def player_snapshot(self) -> PlayerView:
        view = vm.build_player_view(self.session.raw, self.catalog.playable, self.tmdb)
        current = view.get("current")
        if (
            not self.preferences.features["spoilers"]
            or not current
            or not current.get("inLibrary")
            or current["kind"] == "movie"
        ):
            return view
        episode_match = self.catalog.playable[normalize_key(current["path"])]

        def hidden(episode):
            return (
                episode
                and not (episode.get("progress") or {}).get("finished")
                and normalize_key(episode["path"]) not in self.catalog.revealed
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
            field_name: self.session.view.get(field_name)
            for field_name in ("running", "connected", "paused", "idle", "current")
        }

    @property
    def player_time(self) -> dict[str, Any]:
        return {
            key: self.session.view[key] for key in ("position", "positionText", "duration", "remainingText")
        }

    @property
    def player_panel(self) -> dict[str, Any]:
        return {
            key: value
            for key, value in self.session.view.items()
            if key not in ("tracks", "position", "positionText", "remainingText")
        }

    @property
    def player_indicator(self) -> dict[str, Any]:
        return self.playback_summary

    def notify_panel(self) -> None:
        # Position updates can reuse artwork, menus and tracks.
        if self.panel_source is not self.session.view:
            self.panel_source = self.session.view
            self.events.player_panel_changed.emit()

    def refresh(self) -> None:
        view = self.player_snapshot()
        if view != self.session.view:
            self.session.view = view
            self.events.player_changed.emit()
            self.headings.refresh()
            self.titles.sync()

    def update_time_only(self, raw: PlayerState) -> bool:
        if raw.get("position") == self.session.raw.get("position"):
            return False
        previous = self.session.raw.copy()
        previous["position"] = raw["position"]
        if previous != raw:
            return False
        self.session.raw = raw
        self.session.view = vm.with_position(self.session.view, raw.get("position"))
        self.panel_source = self.session.view
        self.events.player_changed.emit()
        return True

    def sync(self) -> None:
        try:
            raw = self.player_manager.state()
        except (PlayerError, OSError):
            self.logger.exception("player state unavailable")
            return
        if raw == self.session.raw:
            return
        if self.update_time_only(raw):
            return
        old_playing_path = (
            self.session.raw.get("path")
            if (self.session.raw.get("running") and not self.session.raw.get("idle"))
            else ""
        )
        old_idle = self.session.raw.get("idle")
        old_paused = self.session.raw.get("paused")
        old_running = bool(self.session.raw.get("running"))
        self.session.raw = raw
        self.session.view = self.player_snapshot()
        self.events.player_changed.emit()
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
            self.scan_state.schedule(600)
        if self.location.page == "status" and old_running != bool(raw.get("running")):
            self.status_page.refresh()
        elif self.location.page == "status" and (
            old_idle != raw.get("idle") or old_paused != raw.get("paused")
        ):
            self.status_page.refresh()
