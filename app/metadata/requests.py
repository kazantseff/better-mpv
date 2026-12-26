"""Request suggestions and ratings for visible episodes."""

from __future__ import annotations

import logging
import os
import threading
from dataclasses import dataclass

from desktop.events import WindowEvents
from desktop.state import CatalogState, Lifetime, NavigationState, PlaybackSession
from library.models import LibraryShow
from media import normalize_key
from personal import Preferences
from playback.state import PlayerState
from tmdb import MetadataService, ProviderError


@dataclass(eq=False, kw_only=True)
class MetadataRequests:
    catalog: CatalogState
    events: WindowEvents
    lifetime: Lifetime
    location: NavigationState
    logger: logging.Logger
    preferences: Preferences
    session: PlaybackSession
    tmdb: MetadataService

    def __post_init__(self) -> None:
        self.suggestion_seq = 0
        self.suggestion_slots = threading.BoundedSemaphore(2)

    def cancel_suggestions(self):
        self.suggestion_seq += 1

    def suggest_titles(self, kind, text):
        self.cancel_suggestions()
        seq = self.suggestion_seq
        query = text.strip()
        if (
            kind not in ("movie", "series", "anime")
            or not 2 <= len(query) <= 200
            or not self.preferences.features["online"]
            or os.path.isabs(query)
            or "\\" in query
        ):
            return 0

        def cancelled():
            return self.lifetime.closing or seq != self.suggestion_seq

        def lookup():
            with self.suggestion_slots:
                if cancelled():
                    return
                results, error = [], ""
                try:
                    results = self.tmdb.suggest_titles(kind, query, cancelled)
                except ProviderError as exc:
                    error = "token" if str(exc) == "no_token" else "network"
                except (OSError, KeyError, TypeError, ValueError, AttributeError):
                    self.logger.exception("Invalid title search response")
                    error = "network"
                if not cancelled():
                    self.events.title_suggestions.emit(seq, results, error)

        threading.Thread(target=lookup, name="title-search", daemon=True).start()
        return seq

    def request_season_ratings(self, season: int) -> None:
        """Prioritize ratings for the selected season."""
        if not self.preferences.features.get("online", True):
            return
        raw = self.catalog.shows.get(self.location.selected_id)
        if not raw:
            return
        try:
            season_number = int(season)
        except (TypeError, ValueError):
            return
        try:
            self.tmdb.request_episode_ratings(raw, [season_number], priority=True)
        except (OSError, ValueError, TypeError, RuntimeError):
            self.logger.exception("episode ratings request failed")

    def show_seasons(self, raw: LibraryShow) -> list[int]:
        seasons: list[int] = []
        for episode in raw.get("episodes") or []:
            if not isinstance(episode, dict):
                continue
            try:
                season = int(episode.get("season") or 0)
            except (TypeError, ValueError):
                continue
            if season not in seasons:
                seasons.append(season)
        if not seasons:
            for info in raw.get("seasons") or []:
                if not isinstance(info, dict):
                    continue
                try:
                    season = int(info.get("season") or 0)
                except (TypeError, ValueError):
                    continue
                if season not in seasons:
                    seasons.append(season)
        return seasons

    def preferred_season(self, raw: LibraryShow) -> int | None:
        target = None
        progress = raw.get("progress")
        if isinstance(progress, dict) and progress.get("active_season") is not None:
            target = progress.get("active_season")
        current = self.session.view.get("current") or {}
        if current and current.get("showId") == raw.get("id") and current.get("season") is not None:
            target = current.get("season")
        if target is None:
            return None
        try:
            return int(target)
        except (TypeError, ValueError):
            return None

    def request_show_ratings(self, show_id: str, preferred_season: int | None = None) -> None:
        if not self.preferences.features.get("online", True):
            return
        raw = self.catalog.shows.get(show_id)
        if not raw:
            return
        seasons = self.show_seasons(raw)
        if preferred_season is not None:
            try:
                season = int(preferred_season)
            except (TypeError, ValueError):
                season = None
            if season is not None and season in seasons:
                seasons.remove(season)
                seasons.insert(0, season)
        if not seasons:
            return
        try:
            self.tmdb.request_episode_ratings(raw, seasons)
        except (OSError, ValueError, TypeError, RuntimeError):
            self.logger.exception("episode ratings request failed")

    def request_current_episode_ratings(self, raw: PlayerState) -> None:
        if not self.preferences.features.get("online", True):
            return
        if not raw.get("running") or raw.get("idle"):
            self.session.rating_player_key = ""
            return
        path = str(raw.get("path") or "")
        key = normalize_key(path) if path else ""
        if not key or key == self.session.rating_player_key:
            return
        episode_match = self.catalog.playable.get(key)
        if not episode_match:
            return
        self.session.rating_player_key = key
        show = episode_match.get("show")
        episode = episode_match.get("episode") or {}
        if not isinstance(show, dict) or not show:
            return
        try:
            season = int(episode.get("season") or 0)
            self.tmdb.request_episode_ratings(show, [season], priority=True)
        except (OSError, ValueError, TypeError, RuntimeError):
            self.logger.exception("episode rating request failed")
