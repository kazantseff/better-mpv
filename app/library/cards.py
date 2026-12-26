"""Project individual library and episode cards for QML."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from PySide6.QtCore import QObject

from desktop.state import CatalogState, NavigationState
from library.rows import card_at
from media import normalize_key
from personal import Preferences


@dataclass(eq=False, kw_only=True)
class CardPresenter:
    catalog: CatalogState
    location: NavigationState
    preferences: Preferences

    @property
    def library_rows(self) -> QObject:
        return self.catalog.rows

    @property
    def library_size(self) -> int:
        return len(self.catalog.visible_cards)

    def library_card(self, index: int) -> dict[str, Any]:
        return card_at(self.catalog.visible_cards, index)

    @property
    def latest_card(self) -> dict[str, Any]:
        return card_at(self.catalog.continue_cards, 0)

    def continue_card(self, index: int) -> dict[str, Any]:
        return card_at(self.catalog.continue_cards, index)

    @property
    def selected_overview(self) -> dict[str, Any]:
        show: dict[str, Any] = dict(self.location.selected_view) if self.location.selected_view else {}
        if show:
            seasons = []
            for item in show["seasons"]:
                season = dict(item)
                season["rowCount"] = len(season.pop("episodes"))
                seasons.append(season)
            show["seasons"] = seasons
        return show

    def selected_episode(self, season_index: int, index: int) -> dict[str, Any]:
        seasons = self.location.selected_view["seasons"] if self.location.selected_view else []
        if not 0 <= season_index < len(seasons):
            return {}
        episodes = seasons[season_index]["episodes"]
        return self.display_episode(episodes[index]) if 0 <= index < len(episodes) else {}

    def display_episode(self, episode):
        if not self.preferences.features["spoilers"] or episode.get("finished"):
            return episode
        if normalize_key(episode["path"]) in self.catalog.revealed:
            return dict(episode, revealed=True)
        return dict(
            episode,
            concealed=True,
            episodeTitle="",
            filename="",
            stillUrl="",
            hasRating=False,
            ratingText="",
            ratingVotes=0,
            rating=0,
            ratingSource="",
        )
